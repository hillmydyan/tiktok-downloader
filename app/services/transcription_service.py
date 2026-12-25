import asyncio
import base64
import random
import re
import time
import uuid
import httpx
from pathlib import Path
from typing import Tuple, Optional, List, Dict, Set
from app.utils.logger import logger
from app.services.settings_service import SettingsService
from app.services.audio_extractor import AudioExtractor

class TranscriptionService:
    # Daftar model Gemini resmi & valid yang mendukung input audio, diurutkan dari yang paling cepat & kuota longgar
    CANDIDATE_MODELS: List[str] = [
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash-lite",
        "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemini-flash-lite-latest",
        "gemini-flash-latest",
    ]
    BASE_API_URL = "https://generativelanguage.googleapis.com/v1beta/models"
    DEFAULT_NINE_ROUTER_BASE_URL = "http://localhost:20128/v1"

    # Fallback kandidat model untuk 9Router jika /v1/models tidak mengembalikan daftar
    NINE_ROUTER_CHAT_FALLBACKS: List[str] = [
        "gemini/gemini-2.5-flash-lite",
        "gemini/gemini-2.5-flash",
        "gemini/gemini-2.0-flash",
        "gc/gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
        "gpt-4o-mini-audio-preview",
        "gpt-4o-audio-preview",
    ]
    NINE_ROUTER_STT_FALLBACKS: List[str] = [
        "whisper-1",
        "openai/whisper-1",
        "groq/whisper-large-v3-turbo",
        "groq/whisper-large-v3",
    ]

    # Batas ukuran audio sebelum otomatis dikompresi ke format STT ringan (Mono 16kHz 32kbps)
    MAX_UNCOMPRESSED_AUDIO_BYTES = 550 * 1024  # 550 KB
    MAX_INLINE_PAYLOAD_BYTES = 15 * 1024 * 1024  # 15 MB

    _semaphore = None
    _semaphore_loop = None
    _client: Optional[httpx.AsyncClient] = None
    _client_loop = None

    # Cache model yang terbukti 404 agar tidak pernah dicoba ulang
    _unavailable_models: Set[str] = set()
    _unavailable_9router_models: Set[str] = set()
    _unavailable_9router_stt_providers: Set[str] = set()
    # Cache hasil GET /v1/models selama 5 menit agar proses bulk tidak menembak /models berulang kali
    _models_cache: Dict[str, Tuple[float, List[str], str]] = {}
    # Cooldown timestamp per (key_suffix, model) saat terkena 429
    _cooldown_until: Dict[str, float] = {}
    _key_rr_index: int = 0

    @classmethod
    def _get_semaphore(cls) -> asyncio.Semaphore:
        """
        Membatasi maksimal 2 request transkripsi paralel ke Gemini pada event loop aktif
        agar saat proses Bulk/Excel tidak memicu rate-limit (429) atau kehabisan bandwidth upload.
        """
        current_loop = asyncio.get_running_loop()
        if cls._semaphore is None or cls._semaphore_loop is not current_loop:
            cls._semaphore = asyncio.Semaphore(2)
            cls._semaphore_loop = current_loop
        return cls._semaphore

    @classmethod
    def _get_client(cls) -> httpx.AsyncClient:
        """
        Menggunakan shared AsyncClient dengan connection pooling pada event loop aktif
        untuk menghindari overhead TCP/TLS handshake berulang.
        """
        current_loop = asyncio.get_running_loop()
        if cls._client is None or cls._client.is_closed or cls._client_loop is not current_loop:
            timeout_cfg = httpx.Timeout(75.0, connect=12.0, write=45.0, read=75.0)
            limits = httpx.Limits(max_connections=10, max_keepalive_connections=5)
            transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=1, limits=limits)
            cls._client = httpx.AsyncClient(transport=transport, timeout=timeout_cfg)
            cls._client_loop = current_loop
        return cls._client

    @classmethod
    def _parse_api_keys(cls, raw_key: str) -> List[str]:
        """
        Mendukung 1 API Key maupun beberapa API Key (dipisahkan koma, titik koma, atau baris baru)
        dengan rotasi otomatis (round-robin) untuk tim multi-user.
        """
        keys = [k.strip() for k in re.split(r"[,;\n\r]+", raw_key or "") if k.strip()]
        if not keys:
            return []
        start = cls._key_rr_index % len(keys)
        cls._key_rr_index += 1
        return keys[start:] + keys[:start]

    @staticmethod
    def _parse_retry_delay(response_text: str, default_sec: float = 10.0) -> float:
        """
        Mengekstrak durasi retry dari pesan error 429 Gemini (misal 'retry in 12.4s' atau 'retryDelay: "15s"').
        """
        match = re.search(r"retry in ([0-9]+(?:\.[0-9]+)?)s", response_text, re.IGNORECASE)
        if not match:
            match = re.search(r'"retryDelay"\s*:\s*"([0-9]+(?:\.[0-9]+)?)s"', response_text)
        if match:
            try:
                val = float(match.group(1))
                return min(max(val, 2.0), 35.0)
            except ValueError:
                pass
        return default_sec

    @staticmethod
    def _detect_mime_type(audio_path: Path, raw_bytes: bytes) -> str:
        header = raw_bytes[:16] if raw_bytes else b""
        ext = audio_path.suffix.lower()

        if header.startswith(b"RIFF"):
            return "audio/wav"
        if b"ftypM4A" in header:
            return "audio/mp4"
        if b"ftyp" in header:
            return "video/mp4" if ext == ".mp4" else "audio/mp4"
        if header.startswith(b"ID3") or ext == ".mp3":
            return "audio/mp3"
        if ext == ".wav":
            return "audio/wav"
        if ext == ".mp4":
            return "video/mp4"
        return "audio/mpeg"

    @classmethod
    async def _prepare_lightweight_audio(cls, media_path: Path) -> Tuple[Path, Optional[Path]]:
        """
        Menjamin file yang dikirim ke Gemini berukuran sangat kecil (Mono 16kHz 32kbps MP3).
        Jika file input adalah video (.mp4) atau audio berukuran > 550KB, otomatis dikompresi ke file temp.
        Mengembalikan (target_path, temp_path_to_cleanup).
        """
        ext = media_path.suffix.lower()
        file_size = media_path.stat().st_size

        needs_compression = (ext == ".mp4") or (file_size > cls.MAX_UNCOMPRESSED_AUDIO_BYTES)
        if not needs_compression:
            return media_path, None

        temp_stt_path = media_path.parent / f"temp_stt_{uuid.uuid4().hex[:8]}.mp3"
        try:
            await AudioExtractor.extract_audio_for_stt(media_path, temp_stt_path)
            if temp_stt_path.exists() and temp_stt_path.stat().st_size > 0:
                return temp_stt_path, temp_stt_path
        except Exception as e:
            logger.warning(f"Kompresi audio STT gagal ({e}), menggunakan file asli jika memungkinkan.")
            if temp_stt_path.exists():
                temp_stt_path.unlink(missing_ok=True)

        if ext == ".mp4" and file_size > cls.MAX_INLINE_PAYLOAD_BYTES:
            raise ValueError("Gagal mengekstrak audio dari video dan ukuran video terlalu besar untuk dikirim langsung.")

        return media_path, None

    @staticmethod
    def _normalize_nine_router_base_url(base_url: Optional[str]) -> str:
        url = (base_url or SettingsService.get_nine_router_base_url() or TranscriptionService.DEFAULT_NINE_ROUTER_BASE_URL).strip().rstrip("/")
        if not url:
            return TranscriptionService.DEFAULT_NINE_ROUTER_BASE_URL
        if not url.startswith(("http://", "https://")):
            url = "http://" + url
        if not url.endswith("/v1"):
            url = url + "/v1"
        return url

    @classmethod
    async def fetch_nine_router_models(cls, api_key: str, base_url: Optional[str] = None) -> Tuple[bool, List[str], str]:
    async def fetch_nine_router_models(cls, api_key: str, base_url: Optional[str] = None, force_refresh: bool = False) -> Tuple[bool, List[str], str]:
        """
        Mengambil daftar model yang aktif di 9Router melalui GET /v1/models.
        Mengambil daftar model yang aktif di 9Router melalui GET /v1/models (dengan cache 5 menit).
        Mengembalikan (ok, list_model_ids, message).
        """
        keys = cls._parse_api_keys(api_key)
        if not keys:
            return False, [], "API Key tidak boleh kosong."

        norm_url = cls._normalize_nine_router_base_url(base_url)
        cache_key = f"{norm_url}:{keys[0][-6:]}"
        if not force_refresh:
            cached = cls._models_cache.get(cache_key)
            if cached and (time.monotonic() - cached[0]) < 300.0:
                return True, list(cached[1]), cached[2]

        models_endpoint = f"{norm_url}/models"
        transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=1)
        last_err = "Tidak dapat terhubung ke 9Router."
        client = cls._get_client()

        async with httpx.AsyncClient(transport=transport, timeout=15.0) as client:
            for key in keys:
                headers = {"Authorization": f"Bearer {key}"}
                try:
                    resp = await client.get(models_endpoint, headers=headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        raw_list = data.get("data", []) if isinstance(data, dict) else []
                        model_ids = [m.get("id") for m in raw_list if isinstance(m, dict) and m.get("id")]
                        return True, model_ids, f"Terhubung ke 9Router ({norm_url}) — {len(model_ids)} model tersedia."
                    elif resp.status_code in (401, 403):
                        err_msg = ""
                        try:
                            err_msg = resp.json().get("error", {}).get("message", "")
                        except Exception:
                            err_msg = resp.text[:120]
                        return False, [], f"API Key 9Router ditolak ({resp.status_code}): {err_msg or 'Unauthorized'}"
                    else:
                        last_err = f"Respon 9Router ({resp.status_code}): {resp.text[:120]}"
                except Exception as e:
                    last_err = f"Gagal koneksi ke {norm_url} ({type(e).__name__}: {e})"
        for key in keys:
            headers = {"Authorization": f"Bearer {key}"}
            try:
                resp = await client.get(models_endpoint, headers=headers, timeout=12.0)
                if resp.status_code == 200:
                    data = resp.json()
                    raw_list = data.get("data", []) if isinstance(data, dict) else []
                    model_ids = [m.get("id") for m in raw_list if isinstance(m, dict) and m.get("id")]
                    msg = f"Terhubung ke 9Router ({norm_url}) — {len(model_ids)} model tersedia."
                    cls._models_cache[cache_key] = (time.monotonic(), list(model_ids), msg)
                    return True, model_ids, msg
                elif resp.status_code in (401, 403):
                    err_msg = ""
                    try:
                        err_msg = resp.json().get("error", {}).get("message", "")
                    except Exception:
                        err_msg = resp.text[:120]
                    return False, [], f"API Key 9Router ditolak ({resp.status_code}): {err_msg or 'Unauthorized'}"
                else:
                    last_err = f"Respon 9Router ({resp.status_code}): {resp.text[:120]}"
            except Exception as e:
                last_err = f"Gagal koneksi ke {norm_url} ({type(e).__name__}: {e})"

        return False, [], last_err

    @classmethod
    def _rank_nine_router_models(cls, available_models: List[str], preferred_model: str = "") -> Tuple[List[str], List[str]]:
        """
        Memisahkan dan mengurutkan kandidat model dari 9Router menjadi (chat_audio_models, stt_whisper_models).
        """
        stt_keywords = ("whisper", "transcribe", "stt", "nova-")
        stt_models: List[str] = []
        gemini_flash_models: List[str] = []
        gemini_other_models: List[str] = []
        audio_chat_models: List[str] = []
        other_models: List[str] = []

        for m in available_models:
            ml = m.lower()
            if any(k in ml for k in stt_keywords):
                stt_models.append(m)
            elif "gemini" in ml and "flash" in ml:
                gemini_flash_models.append(m)
            elif "gemini" in ml:
                gemini_other_models.append(m)
            elif "audio" in ml or "omni" in ml or "gpt-4o" in ml:
                audio_chat_models.append(m)
            else:
                other_models.append(m)

        # Prioritaskan flash-lite lalu flash
        gemini_flash_models.sort(key=lambda x: (0 if "lite" in x.lower() else 1, x))
        chat_candidates = gemini_flash_models + gemini_other_models + audio_chat_models

        if not available_models:
            chat_candidates = list(cls.NINE_ROUTER_CHAT_FALLBACKS)
        elif not chat_candidates:
            chat_candidates = other_models[:3]

        if not stt_models:
            has_groq = any(m.lower().startswith("groq/") for m in available_models)
            if has_groq:
                stt_models = [
                    "groq/whisper-large-v3-turbo",
                    "groq/whisper-large-v3",
                    "whisper-1",
                    "openai/whisper-1",
                ]
            else:
                stt_models = list(cls.NINE_ROUTER_STT_FALLBACKS)

        if preferred_model:
            pref = preferred_model.strip()
            if any(k in pref.lower() for k in stt_keywords):
                stt_models = [pref] + [m for m in stt_models if m != pref]
            else:
                chat_candidates = [pref] + [m for m in chat_candidates if m != pref]

        return chat_candidates, stt_models

    @classmethod
    async def test_api_key(
        cls,
        api_key: str,
        provider: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Menguji validitas API Key (mendukung 9Router / OpenAI-compatible maupun Google Gemini Direct).
        """
        keys = cls._parse_api_keys(api_key)
        if not keys:
            return False, "API Key tidak boleh kosong."

        active_provider = SettingsService.resolve_active_provider(api_key=keys[0], provider=provider)
        if active_provider == "9ROUTER":
            ok, models, msg = await cls.fetch_nine_router_models(api_key, base_url=base_url)
            ok, models, msg = await cls.fetch_nine_router_models(api_key, base_url=base_url, force_refresh=True)
            if ok:
                return True, msg
            # Jika /models gagal karena endpoint proxy tertentu tidak expose /models, coba test /chat/completions
            norm_url = cls._normalize_nine_router_base_url(base_url)
            test_model = (model or "").strip() or "gemini/gemini-2.5-flash"
            transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=1)
            async with httpx.AsyncClient(transport=transport, timeout=15.0) as client:
                try:
                    resp = await client.post(
                        f"{norm_url}/chat/completions",
                        headers={"Authorization": f"Bearer {keys[0]}"},
                        json={
                            "model": test_model,
                            "messages": [{"role": "user", "content": "Balas hanya dengan kata OK"}],
                            "max_tokens": 5,
                        },
                    )
                    if resp.status_code == 200:
                        return True, f"API Key 9Router valid! Terhubung ke {norm_url} ({test_model})."
                    if resp.status_code in (401, 403):
                        return False, f"API Key 9Router ditolak ({resp.status_code})."
                except Exception:
                    pass
            return False, msg

        payload = {
            "contents": [
                {
                    "parts": [{"text": "Balas hanya dengan kata 'OK'."}]
                }
            ]
        }

        last_error = "Tidak ada model yang merespon."
        transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=1)
        async with httpx.AsyncClient(transport=transport, timeout=15.0) as client:
            for key in keys:
                for cand_model in cls.CANDIDATE_MODELS:
                    if cand_model in cls._unavailable_models:
                        continue
                    url = f"{cls.BASE_API_URL}/{cand_model}:generateContent?key={key}"
                    try:
                        response = await client.post(url, json=payload)
                        if response.status_code == 200:
                            key_info = f" ({len(keys)} API Key terdaftar)" if len(keys) > 1 else ""
                            return True, f"API Key valid! Terhubung ke Google Gemini ({cand_model}){key_info}."
                        elif response.status_code == 429:
                            last_error = f"Model {cand_model} sedang mencapai batas request (429)."
                            continue
                        elif response.status_code in [400, 403]:
                            error_data = response.json().get("error", {})
                            msg = error_data.get("message", "API Key tidak valid.")
                            return False, f"Gagal validasi ({response.status_code}): {msg}"
                        elif response.status_code == 404:
                            cls._unavailable_models.add(cand_model)
                            last_error = f"Model {cand_model} (404)"
                            continue
                        elif response.status_code == 503:
                            last_error = f"Model {cand_model} (503)"
                            continue
                        else:
                            last_error = f"Respon server ({response.status_code}): {response.text[:100]}"
                    except Exception as e:
                        last_error = f"{type(e).__name__}: {e}"
                        continue

        return False, f"Koneksi gagal: {last_error}"

    @classmethod
    async def transcribe_audio(cls, audio_path: Path, api_key: Optional[str] = None) -> str:
        """
        Mentranskripsikan file audio menjadi teks menggunakan Google Gemini API.
        Dilengkapi:
        - Kompresi audio otomatis (Mono 16kHz 32kbps) agar upload cepat (<1 detik) & hemat bandwidth kantor
        - Cooldown tracking per-model & multi-round backoff + random jitter agar tahan multi-user rate limit (429)
        - Rotasi API Key jika diatur lebih dari satu key
        """
        if not audio_path.exists():
            raise FileNotFoundError(f"File audio tidak ditemukan: {audio_path}")

        raw_key = (api_key or SettingsService.get_gemini_api_key() or "").strip()
        keys = cls._parse_api_keys(raw_key)
        if not keys:
            raise ValueError("API Key transkripsi belum disetel. Buka menu 'Pengaturan API' untuk memasukkan API Key.")

        active_provider = SettingsService.resolve_active_provider(api_key=keys[0])
        logger.info(f"Memulai persiapan transkripsi audio ({active_provider}): {audio_path.name}")

        target_path, temp_stt_path = await cls._prepare_lightweight_audio(audio_path)
        try:
            with open(target_path, "rb") as f:
                audio_bytes = f.read()

            if len(audio_bytes) > cls.MAX_INLINE_PAYLOAD_BYTES:
                raise ValueError(f"Ukuran file media terlalu besar ({len(audio_bytes)//1024} KB) untuk transkripsi inline.")

            b64_audio = base64.b64encode(audio_bytes).decode("utf-8")
            mime_type = cls._detect_mime_type(target_path, audio_bytes)

            prompt = (
                "Kamu adalah asisten transkripsi profesional untuk tim copywriting dan konten kreator. "
                "Tolong transkripsikan seluruh isi percakapan, narasi, lagu, atau ucapan yang ada pada audio ini "
                "secara akurat dan lengkap ke dalam teks yang rapi. "
                "Aturan:\n"
                "1. Tuliskan ucapan apa adanya tanpa menghilangkan konteks penting.\n"
                "2. Gunakan tanda baca dan pemisah kalimat yang rapi agar enak dibaca.\n"
                "3. Jika ada istilah produk, brand, atau slang, tuliskan sesuai konteks aslinya.\n"
                "4. Berikan HANYA teks hasil transkripsinya saja, tanpa kata pengantar atau penutup apapun."
            )

            if active_provider == "9ROUTER":
                return await cls._transcribe_via_nine_router(
                    keys=keys,
                    audio_path=target_path,
                    audio_bytes=audio_bytes,
                    b64_audio=b64_audio,
                    mime_type=mime_type,
                    prompt=prompt,
                )

            payload = {
                "contents": [
                    {
                        "parts": [
                            {"text": prompt},
                            {
                                "inline_data": {
                                    "mime_type": mime_type,
                                    "data": b64_audio
                                }
                            }
                        ]
                    }
                ],
                "generationConfig": {
                    "temperature": 0.2
                }
            }

            last_error = "Tidak ada model yang berhasil merespon"
            hit_quota_429 = False
            max_rounds = 3

            sem = cls._get_semaphore()
            async with sem:
                # Jitter kecil sebelum mulai untuk mencegah beberapa worker menembak di milidetik yang sama
                await asyncio.sleep(random.uniform(0.15, 0.75))
                client = cls._get_client()

                for round_idx in range(1, max_rounds + 1):
                    active_models = [m for m in cls.CANDIDATE_MODELS if m not in cls._unavailable_models]
                    if not active_models:
                        cls._unavailable_models.clear()
                        active_models = list(cls.CANDIDATE_MODELS)

                    earliest_ready_wait = None

                    for key in keys:
                        key_id = key[-6:] if len(key) >= 6 else key
                        for model in active_models:
                            cd_key = f"{key_id}:{model}"
                            now = time.monotonic()
                            cd_until = cls._cooldown_until.get(cd_key, 0.0)
                            if cd_until > now:
                                rem = cd_until - now
                                if earliest_ready_wait is None or rem < earliest_ready_wait:
                                    earliest_ready_wait = rem
                                continue

                            url = f"{cls.BASE_API_URL}/{model}:generateContent?key={key}"
                            try:
                                logger.info(
                                    f"Transkripsi via {model} (percobaan {round_idx}/{max_rounds}, "
                                    f"mime={mime_type}, size={len(audio_bytes)//1024}KB)..."
                                )
                                response = await client.post(url, json=payload)

                                if response.status_code == 429:
                                    hit_quota_429 = True
                                    retry_delay = cls._parse_retry_delay(response.text, default_sec=8.0 + round_idx * 3.0)
                                    jitter = random.uniform(0.8, 3.2)
                                    cooldown_sec = retry_delay + jitter
                                    cls._cooldown_until[cd_key] = time.monotonic() + cooldown_sec
                                    if earliest_ready_wait is None or cooldown_sec < earliest_ready_wait:
                                        earliest_ready_wait = cooldown_sec
                                    last_error = f"Batas request/kuota tercapai pada {model} (429)"
                                    logger.warning(
                                        f"{last_error} -> cooldown {cooldown_sec:.1f}s, beralih ke model/key alternatif..."
                                    )
                                    await asyncio.sleep(random.uniform(0.4, 1.2))
                                    continue

                                elif response.status_code == 403:
                                    error_msg = response.json().get("error", {}).get("message", "API Key tidak memiliki akses")
                                    logger.error(f"Gemini API error (403): {error_msg}")
                                    if len(keys) > 1:
                                        last_error = f"API Key ditolak (403): {error_msg}"
                                        break
                                    raise ValueError(f"Gemini API Key ditolak (403): {error_msg}")

                                elif response.status_code == 400:
                                    error_msg = response.json().get("error", {}).get("message", "Bad Request")
                                    if "api_key" in error_msg.lower() or "api key" in error_msg.lower():
                                        if len(keys) > 1:
                                            last_error = f"API Key tidak valid: {error_msg}"
                                            break
                                        raise ValueError(f"API Key Gemini tidak valid: {error_msg}")
                                    logger.warning(f"Model {model} mengembalikan 400 ({error_msg}), mencoba model alternatif...")
                                    last_error = f"Model {model} (400): {error_msg}"
                                    continue

                                elif response.status_code == 404:
                                    logger.warning(f"Model {model} tidak ditemukan (404), menonaktifkan dari kandidat...")
                                    cls._unavailable_models.add(model)
                                    last_error = f"Model {model} (404)"
                                    continue

                                elif response.status_code in [408, 500, 502, 503, 504]:
                                    logger.warning(
                                        f"Model {model} sedang sibuk ({response.status_code}), mencoba model alternatif..."
                                    )
                                    cls._cooldown_until[cd_key] = time.monotonic() + 5.0 + random.uniform(0.5, 2.0)
                                    last_error = f"Model {model} ({response.status_code})"
                                    await asyncio.sleep(random.uniform(0.6, 1.5))
                                    continue

                                response.raise_for_status()
                                data = response.json()

                                candidates = data.get("candidates") or []
                                if not candidates:
                                    return "(Tidak ada suara terdeteksi dalam audio)"

                                content_obj = candidates[0].get("content") or {}
                                parts = content_obj.get("parts") or []
                                if parts and isinstance(parts[0], dict) and "text" in parts[0]:
                                    transcript = parts[0]["text"].strip()
                                    logger.info(
                                        f"Transkripsi BERHASIL via {model} untuk {audio_path.name} ({len(transcript)} karakter)."
                                    )
                                    return transcript
                                else:
                                    finish_reason = candidates[0].get("finishReason", "")
                                    if finish_reason and finish_reason not in ["STOP", "MAX_TOKENS"]:
                                        logger.warning(
                                            f"Model {model} finishReason={finish_reason}, mencoba model alternatif..."
                                        )
                                        last_error = f"Model {model} finishReason={finish_reason}"
                                        continue
                                    return "(Audio tidak memuat percakapan atau suara ucapan)"

                            except (httpx.TimeoutException, httpx.RequestError) as net_err:
                                err_detail = f"{type(net_err).__name__}: {net_err}".strip(": ")
                                logger.warning(f"Koneksi ke {model} timeout/error ({err_detail}), mencoba model alternatif...")
                                last_error = err_detail
                                await asyncio.sleep(random.uniform(0.8, 2.0))
                                continue

                    # Jika ronde ini belum berhasil (misal semua model sedang cooldown 429 karena dipakai banyak orang),
                    # tunggu hingga model tercepat selesai cooldown + random jitter sebelum masuk ronde berikutnya.
                    if round_idx < max_rounds:
                        wait_sec = min(earliest_ready_wait or (5.0 * round_idx), 18.0) + random.uniform(0.8, 3.0)
                        logger.info(
                            f"Semua model sedang padat/cooldown pada ronde {round_idx}/{max_rounds}. "
                            f"Menunggu {wait_sec:.1f} detik sebelum mencoba kembali..."
                        )
                        await asyncio.sleep(wait_sec)

            if hit_quota_429:
                raise ValueError(
                    "Batas kuota/rate-limit Gemini API tercapai (Error 429) karena trafik tinggi. "
                    "Tips: Gunakan API Key berbeda untuk tiap komputer atau masukkan beberapa API Key (dipisahkan koma) di 'Pengaturan API'."
                )
            raise ValueError(f"Gagal melakukan transkripsi pada semua model: {last_error}")
        finally:
            if temp_stt_path and temp_stt_path.exists():
                temp_stt_path.unlink(missing_ok=True)

    @classmethod
    async def _transcribe_via_nine_router(
        cls,
        keys: List[str],
        audio_path: Path,
        audio_bytes: bytes,
        b64_audio: str,
        mime_type: str,
        prompt: str,
        base_url: Optional[str] = None,
        preferred_model: Optional[str] = None,
    ) -> str:
        """
        Mentranskripsikan audio melalui 9Router OpenAI-compatible Gateway:
        1. Auto-discover model yang aktif di 9Router via /v1/models (atau pakai model pilihan user).
        2. Coba /v1/chat/completions dengan payload input_audio (multimodal Gemini / GPT-4o-audio).
        3. Fallback ke /v1/audio/transcriptions jika tersedia STT model (Whisper / Groq / Deepgram).
        """
        norm_url = cls._normalize_nine_router_base_url(base_url)
        pref_model = (preferred_model if preferred_model is not None else SettingsService.get_nine_router_model()).strip()

        audio_format = "wav" if "wav" in mime_type else ("mp4" if "mp4" in mime_type else "mp3")
        discovered_models: List[str] = []
        ok_models, fetched_models, fetch_msg = await cls.fetch_nine_router_models(keys[0], base_url=norm_url)
        if ok_models and fetched_models:
            discovered_models = fetched_models
        elif not ok_models and "ditolak" in fetch_msg.lower():
            raise ValueError(fetch_msg)

        chat_candidates, stt_candidates = cls._rank_nine_router_models(discovered_models, preferred_model=pref_model)

        # Jika server 9Router memiliki provider Groq atau model STT khusus (atau user memilih model whisper/stt),
        # dahulukan endpoint /v1/audio/transcriptions karena jauh lebih cepat (<1 detik) & akurat.
        stt_keywords = ("whisper", "transcribe", "stt", "nova-")
        prefer_stt_first = (
            any(k in pref_model.lower() for k in stt_keywords)
            or (
                not pref_model
                and (
                    any(m.lower().startswith("groq/") for m in discovered_models)
                    or any(any(k in m.lower() for k in stt_keywords) for m in discovered_models)
                )
            )
        )

        last_error = fetch_msg or "Tidak ada model 9Router yang berhasil merespon"
        hit_quota_429 = False
        max_rounds = 3
        skipped_models: Set[str] = {
            m for m in chat_candidates if f"{norm_url}:{m}" in cls._unavailable_9router_models
        }
        skipped_stt_providers: Set[str] = {
            p for p in ("groq", "openai", "whisper-1") if f"{norm_url}:{p}" in cls._unavailable_9router_stt_providers
        }

        async def _try_stt_pass(client_obj: httpx.AsyncClient, headers_obj: Dict[str, str], key_id_val: str) -> Optional[str]:
            nonlocal last_error, hit_quota_429
            for stt_model in stt_candidates:
                prov_prefix = stt_model.split("/")[0] if "/" in stt_model else stt_model
                if prov_prefix in skipped_stt_providers:
                    continue
                cd_key = f"9r-stt:{key_id_val}:{stt_model}"
                if cls._cooldown_until.get(cd_key, 0.0) > time.monotonic():
                    continue
                try:
                    logger.info(f"Mencoba 9Router STT /audio/transcriptions via {stt_model}...")
                    files = {"file": (audio_path.name, audio_bytes, mime_type)}
                    form_data = {"model": stt_model, "response_format": "json"}
                    resp = await client_obj.post(
                        f"{norm_url}/audio/transcriptions",
                        headers=headers_obj,
                        data=form_data,
                        files=files,
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        text = (data.get("text") or "").strip() if isinstance(data, dict) else str(data).strip()
                        if text:
                            logger.info(
                                f"Transkripsi 9Router STT BERHASIL via {stt_model} ({len(text)} karakter)."
                            )
                            return text
                    elif resp.status_code == 429:
                        hit_quota_429 = True
                        cls._cooldown_until[cd_key] = time.monotonic() + 10.0
                        last_error = f"Rate limit 9Router STT {stt_model} (429)"
                    elif resp.status_code in (401, 403):
                        raise ValueError(f"API Key 9Router ditolak ({resp.status_code}).")
                    else:
                        err_txt = resp.text[:160]
                        if "no credentials" in err_txt.lower() or "no active credentials" in err_txt.lower():
                            skipped_stt_providers.add(prov_prefix)
                            cls._unavailable_9router_stt_providers.add(f"{norm_url}:{prov_prefix}")
                        last_error = f"9Router STT {stt_model} ({resp.status_code}): {err_txt}"
                except (httpx.TimeoutException, httpx.RequestError) as net_err:
                    last_error = f"Koneksi 9Router STT gagal: {type(net_err).__name__}: {net_err}"
            return None

        async def _try_chat_pass(client_obj: httpx.AsyncClient, headers_obj: Dict[str, str], key_id_val: str, round_i: int) -> Tuple[Optional[str], Optional[float], bool]:
            nonlocal last_error, hit_quota_429
            local_earliest = None
            for model in chat_candidates:
                if model in skipped_models:
                    continue
                cd_key = f"9r:{key_id_val}:{model}"
                now = time.monotonic()
                cd_until = cls._cooldown_until.get(cd_key, 0.0)
                if cd_until > now:
                    rem = cd_until - now
                    if local_earliest is None or rem < local_earliest:
                        local_earliest = rem
                    continue

                chat_payload = {
                    "model": model,
                    "stream": False,
                    "temperature": 0.2,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt},
                                {
                                    "type": "input_audio",
                                    "input_audio": {
                                        "data": b64_audio,
                                        "format": audio_format,
                                    },
                                },
                            ],
                        }
                    ],
                }

                try:
                    logger.info(
                        f"Transkripsi 9Router via {model} (percobaan {round_i}/{max_rounds}, "
                        f"format={audio_format}, size={len(audio_bytes)//1024}KB)..."
                    )
                    resp = await client_obj.post(f"{norm_url}/chat/completions", headers=headers_obj, json=chat_payload)

                    if resp.status_code == 429:
                        body_lower = resp.text.lower()
                        if "freeusagelimiterror" in body_lower or "free models work in opencode" in body_lower:
                            skipped_models.add(model)
                            cls._unavailable_9router_models.add(f"{norm_url}:{model}")
                            last_error = f"Model {model} butuh akun berbayar / limit gratis OpenCode"
                            logger.warning(last_error)
                            continue
                        hit_quota_429 = True
                        retry_delay = cls._parse_retry_delay(resp.text, default_sec=6.0 + round_i * 3.0)
                        cooldown_sec = retry_delay + random.uniform(0.8, 2.8)
                        cls._cooldown_until[cd_key] = time.monotonic() + cooldown_sec
                        if local_earliest is None or cooldown_sec < local_earliest:
                            local_earliest = cooldown_sec
                        last_error = f"Rate limit 9Router pada {model} (429)"
                        logger.warning(f"{last_error} -> cooldown {cooldown_sec:.1f}s...")
                        continue
                    elif resp.status_code in (401, 403):
                        err_msg = resp.text[:150]
                        try:
                            err_msg = resp.json().get("error", {}).get("message", err_msg)
                        except Exception:
                            pass
                        if len(keys) > 1:
                            last_error = f"API Key 9Router ditolak ({resp.status_code}): {err_msg}"
                            return None, local_earliest, True
                        raise ValueError(f"API Key 9Router ditolak ({resp.status_code}): {err_msg}")
                    elif resp.status_code in (400, 404, 422):
                        err_msg = resp.text[:180]
                        try:
                            err_msg = resp.json().get("error", {}).get("message", err_msg)
                        except Exception:
                            pass
                        logger.warning(f"9Router model {model} tidak cocok/gagal ({resp.status_code}): {err_msg}")
                        skipped_models.add(model)
                        cls._unavailable_9router_models.add(f"{norm_url}:{model}")
                        last_error = f"Model {model} ({resp.status_code}): {err_msg}"
                        continue
                    elif resp.status_code in (408, 500, 502, 503, 504):
                        err_body = resp.text[:220]
                        if "[402]" in err_body or "billed" in err_body.lower() or "freeusagelimiterror" in err_body.lower():
                            skipped_models.add(model)
                            cls._unavailable_9router_models.add(f"{norm_url}:{model}")
                            last_error = f"Model {model} memerlukan saldo/billing di provider upstream ({resp.status_code})"
                            logger.warning(last_error)
                            continue
                        cls._cooldown_until[cd_key] = time.monotonic() + 5.0 + random.uniform(0.5, 2.0)
                        last_error = f"Server 9Router sibuk ({resp.status_code}) pada {model}"
                        continue

                    resp.raise_for_status()
                    data = resp.json()
                    choices = data.get("choices") or []
                    if choices:
                        msg_obj = choices[0].get("message") or {}
                        content = msg_obj.get("content")
                        if isinstance(content, list):
                            text_parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("text")]
                            content = "\n".join(text_parts)
                        if isinstance(content, str) and content.strip():
                            transcript = content.strip()
                            low_t = transcript.lower()
                            if any(
                                phrase in low_t
                                for phrase in (
                                    "can't process audio",
                                    "cannot process audio",
                                    "no audio input",
                                    "don't have audio",
                                    "do not have audio",
                                    "unable to process audio",
                                )
                            ):
                                skipped_models.add(model)
                                cls._unavailable_9router_models.add(f"{norm_url}:{model}")
                                last_error = f"Model {model} tidak mendukung input audio"
                                logger.warning(last_error)
                                continue
                            logger.info(
                                f"Transkripsi 9Router BERHASIL via {model} untuk {audio_path.name} ({len(transcript)} karakter)."
                            )
                            return transcript, local_earliest, False
                    return "(Audio tidak memuat percakapan atau suara ucapan)", local_earliest, False

                except (httpx.TimeoutException, httpx.RequestError) as net_err:
                    last_error = f"Koneksi 9Router ({norm_url}) gagal: {type(net_err).__name__}: {net_err}"
                    logger.warning(last_error)
                    await asyncio.sleep(random.uniform(0.6, 1.5))
                    continue

            return None, local_earliest, False

        sem = cls._get_semaphore()
        async with sem:
            await asyncio.sleep(random.uniform(0.15, 0.55))
            client = cls._get_client()

            for round_idx in range(1, max_rounds + 1):
                earliest_ready_wait = None

                for key in keys:
                    key_id = key[-6:] if len(key) >= 6 else key
                    headers = {"Authorization": f"Bearer {key}"}

                    if prefer_stt_first:
                        stt_res = await _try_stt_pass(client, headers, key_id)
                        if stt_res:
                            return stt_res
                        chat_res, local_wait, key_rejected = await _try_chat_pass(client, headers, key_id, round_idx)
                        if chat_res:
                            return chat_res
                    else:
                        chat_res, local_wait, key_rejected = await _try_chat_pass(client, headers, key_id, round_idx)
                        if chat_res:
                            return chat_res
                        if not key_rejected:
                            stt_res = await _try_stt_pass(client, headers, key_id)
                            if stt_res:
                                return stt_res

                    if local_wait is not None and (earliest_ready_wait is None or local_wait < earliest_ready_wait):
                        earliest_ready_wait = local_wait

                # Jika seluruh model chat & STT sudah ditandai tidak tersedia/tanpa kredensial, hentikan retry sia-sia
                all_chat_skipped = all(m in skipped_models for m in chat_candidates)
                all_stt_skipped = all(
                    (m.split("/")[0] if "/" in m else m) in skipped_stt_providers for m in stt_candidates
                )
                if all_chat_skipped and all_stt_skipped:
                    raise ValueError(
                        f"Server 9Router ({norm_url}) belum memiliki provider Audio/STT yang aktif "
                        "(tambahkan kredensial Gemini, Groq Whisper, atau OpenAI di dashboard 9Router Anda). "
                        f"Detail terakhir: {last_error}"
                    )

                if round_idx < max_rounds:
                    wait_sec = min(earliest_ready_wait or (4.0 * round_idx), 15.0) + random.uniform(0.6, 2.0)
                    logger.info(f"Menunggu {wait_sec:.1f}s sebelum mencoba ulang 9Router (ronde {round_idx}/{max_rounds})...")
                    await asyncio.sleep(wait_sec)

        if hit_quota_429:
            raise ValueError(f"Rate limit 9Router tercapai (429): {last_error}")
        raise ValueError(f"Gagal transkripsi via 9Router ({norm_url}): {last_error}")
