import asyncio
import base64
import httpx
from pathlib import Path
from typing import Tuple, Optional, List
from app.utils.logger import logger
from app.services.settings_service import SettingsService

class TranscriptionService:
    # Daftar model Gemini aktif berurutan dari yang paling cepat & hemat kuota
    CANDIDATE_MODELS: List[str] = [
        "gemini-flash-lite-latest",
        "gemini-2.5-flash-lite",
        "gemini-3.5-flash-lite",
        "gemini-flash-latest",
        "gemini-2.5-flash",
        "gemini-3.5-flash",
        "gemini-3.1-flash-lite",
    ]
    BASE_API_URL = "https://generativelanguage.googleapis.com/v1beta/models"

    _semaphore = None
    _semaphore_loop = None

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
    async def test_api_key(cls, api_key: str) -> Tuple[bool, str]:
        """
        Menguji validitas Gemini API Key dengan request ringan ke model yang tersedia.
        """
        api_key = api_key.strip()
        if not api_key:
            return False, "API Key tidak boleh kosong."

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
            for model in cls.CANDIDATE_MODELS:
                url = f"{cls.BASE_API_URL}/{model}:generateContent?key={api_key}"
                try:
                    response = await client.post(url, json=payload)
                    if response.status_code == 200:
                        return True, f"API Key valid! Terhubung ke Google Gemini ({model})."
                    elif response.status_code == 429:
                        last_error = f"Model {model} mencapai batas request (429)."
                        continue
                    elif response.status_code in [400, 403]:
                        error_data = response.json().get("error", {})
                        msg = error_data.get("message", "API Key tidak valid.")
                        return False, f"Gagal validasi ({response.status_code}): {msg}"
                    elif response.status_code in [404, 503]:
                        last_error = f"Model {model} ({response.status_code})"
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
        Mendukung pembatasan konkurensi (bulk-safe) serta fallback otomatis antar model jika terjadi 429/404/503/timeout.
        """
        if not audio_path.exists():
            raise FileNotFoundError(f"File audio tidak ditemukan: {audio_path}")

        key = (api_key or SettingsService.get_gemini_api_key() or "").strip()
        if not key:
            raise ValueError("API Key Gemini belum disetel. Buka menu 'Pengaturan API' untuk memasukkan API Key.")

        logger.info(f"Memulai transkripsi audio: {audio_path.name}")
        
        with open(audio_path, "rb") as f:
            audio_bytes = f.read()
            
        b64_audio = base64.b64encode(audio_bytes).decode("utf-8")
        mime_type = cls._detect_mime_type(audio_path, audio_bytes)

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
        timeout_cfg = httpx.Timeout(90.0, connect=15.0, write=60.0, read=90.0)

        sem = cls._get_semaphore()
        async with sem:
            transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=1)
            async with httpx.AsyncClient(transport=transport, timeout=timeout_cfg) as client:
                for idx, model in enumerate(cls.CANDIDATE_MODELS):
                    url = f"{cls.BASE_API_URL}/{model}:generateContent?key={key}"
                    try:
                        logger.info(f"Mencoba transkripsi menggunakan model: {model} (mime={mime_type}, size={len(audio_bytes)//1024}KB)...")
                        response = await client.post(url, json=payload)
                        
                        if response.status_code == 429:
                            hit_quota_429 = True
                            last_error = f"Batas request/kuota tercapai pada {model} (429)"
                            logger.warning(f"{last_error}, menunggu sejenak sebelum mencoba model alternatif...")
                            await asyncio.sleep(2.0 + idx * 0.5)
                            continue
                        elif response.status_code == 403:
                            error_msg = response.json().get("error", {}).get("message", "API Key tidak memiliki akses")
                            logger.error(f"Gemini API error (403): {error_msg}")
                            raise ValueError(f"Gemini API Key ditolak (403): {error_msg}")
                        elif response.status_code == 400:
                            error_msg = response.json().get("error", {}).get("message", "Bad Request")
                            if "api_key" in error_msg.lower() or "api key" in error_msg.lower():
                                raise ValueError(f"API Key Gemini tidak valid: {error_msg}")
                            logger.warning(f"Model {model} mengembalikan 400 ({error_msg}), mencoba model alternatif...")
                            last_error = f"Model {model} (400): {error_msg}"
                            continue
                        elif response.status_code in [404, 408, 500, 502, 503, 504]:
                            logger.warning(f"Model {model} tidak tersedia/sibuk ({response.status_code}), mencoba model alternatif...")
                            last_error = f"Model {model} ({response.status_code})"
                            await asyncio.sleep(1.0)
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
                            logger.info(f"Transkripsi BERHASIL via {model} untuk {audio_path.name} ({len(transcript)} karakter).")
                            return transcript
                        else:
                            finish_reason = candidates[0].get("finishReason", "")
                            if finish_reason and finish_reason not in ["STOP", "MAX_TOKENS"]:
                                logger.warning(f"Model {model} finishReason={finish_reason}, mencoba model alternatif...")
                                last_error = f"Model {model} finishReason={finish_reason}"
                                continue
                            return "(Audio tidak memuat percakapan atau suara ucapan)"
                    except (httpx.TimeoutException, httpx.RequestError) as net_err:
                        err_detail = f"{type(net_err).__name__}: {net_err}".strip(": ")
                        logger.warning(f"Koneksi ke {model} timeout/error ({err_detail}), mencoba model alternatif...")
                        last_error = err_detail
                        await asyncio.sleep(1.5)
                        continue

        if hit_quota_429:
            raise ValueError("Batas kuota/rate-limit Gemini API tercapai (Error 429) pada seluruh model. Silakan tunggu beberapa saat atau ganti API Key di menu 'Pengaturan API'.")
        raise ValueError(f"Gagal melakukan transkripsi pada semua model: {last_error}")
