import base64
import httpx
from pathlib import Path
from typing import Tuple, Optional, List
from app.utils.logger import logger
from app.services.settings_service import SettingsService

class TranscriptionService:
    # Daftar model Gemini berurutan dari yang paling stabil & cepat
    CANDIDATE_MODELS: List[str] = [
        "gemini-flash-lite-latest",
        "gemini-3.5-flash-lite",
        "gemini-flash-latest",
        "gemini-3.1-flash-lite",
        "gemini-2.5-flash",
        "gemini-1.5-flash"
    ]
    BASE_API_URL = "https://generativelanguage.googleapis.com/v1beta/models"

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
        async with httpx.AsyncClient(timeout=15.0) as client:
            for model in cls.CANDIDATE_MODELS:
                url = f"{cls.BASE_API_URL}/{model}:generateContent?key={api_key}"
                try:
                    response = await client.post(url, json=payload)
                    if response.status_code == 200:
                        return True, f"API Key valid! Terhubung ke Google Gemini ({model})."
                    elif response.status_code == 429:
                        return False, "Batas kuota API tercapai (Error 429 - Resource Exhausted)."
                    elif response.status_code in [400, 403]:
                        error_data = response.json().get("error", {})
                        msg = error_data.get("message", "API Key tidak valid.")
                        return False, f"Gagal validasi ({response.status_code}): {msg}"
                    elif response.status_code in [404, 503]:
                        # Model lama atau sedang sibuk, coba model berikutnya
                        last_error = f"Model {model} ({response.status_code}): {response.text[:80]}"
                        continue
                    else:
                        last_error = f"Respon server ({response.status_code}): {response.text[:100]}"
                except Exception as e:
                    last_error = str(e)
                    continue

        return False, f"Koneksi gagal: {last_error}"

    @classmethod
    async def transcribe_audio(cls, audio_path: Path, api_key: Optional[str] = None) -> str:
        """
        Mentranskripsikan file audio menjadi teks menggunakan Google Gemini API.
        Mendukung fallback otomatis jika salah satu model 404/503.
        """
        if not audio_path.exists():
            raise FileNotFoundError(f"File audio tidak ditemukan: {audio_path}")

        key = api_key or SettingsService.get_gemini_api_key()
        if not key:
            raise ValueError("API Key Gemini belum disetel. Buka menu '⚙️ Pengaturan API' untuk memasukkan API Key.")

        logger.info(f"Memulai transkripsi audio: {audio_path.name}")
        
        # Baca file audio dan ubah ke Base64
        with open(audio_path, "rb") as f:
            audio_bytes = f.read()
            
        b64_audio = base64.b64encode(audio_bytes).decode("utf-8")
        
        # Tentukan mime type
        ext = audio_path.suffix.lower()
        if ext == ".mp3":
            mime_type = "audio/mp3"
        elif ext == ".wav":
            mime_type = "audio/wav"
        elif ext == ".mp4":
            mime_type = "video/mp4"
        else:
            mime_type = "audio/mpeg"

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

        last_error = None
        async with httpx.AsyncClient(timeout=45.0) as client:
            for model in cls.CANDIDATE_MODELS:
                url = f"{cls.BASE_API_URL}/{model}:generateContent?key={key}"
                try:
                    logger.info(f"Mencoba transkripsi menggunakan model: {model}...")
                    response = await client.post(url, json=payload)
                    
                    if response.status_code == 429:
                        logger.error("Batas kuota Gemini API tercapai (Error 429).")
                        raise ValueError("Batas kuota Gemini API tercapai (Error 429). Silakan ganti API Key di menu '⚙️ Pengaturan API'.")
                    elif response.status_code in [400, 403]:
                        error_msg = response.json().get("error", {}).get("message", "API Key tidak valid")
                        logger.error(f"Gemini API error ({response.status_code}): {error_msg}")
                        raise ValueError(f"Gemini API error ({response.status_code}): {error_msg}")
                    elif response.status_code in [404, 503]:
                        logger.warning(f"Model {model} tidak tersedia ({response.status_code}), mencoba model alternatif...")
                        last_error = f"Model {model} ({response.status_code})"
                        continue
                    
                    response.raise_for_status()
                    data = response.json()
                    
                    candidates = data.get("candidates", [])
                    if not candidates:
                        return "(Tidak ada suara terdeteksi dalam audio)"
                    
                    parts = candidates[0].get("content", {}).get("parts", [])
                    if parts and "text" in parts[0]:
                        transcript = parts[0]["text"].strip()
                        logger.info(f"Transkripsi BERHASIL via {model} untuk {audio_path.name} ({len(transcript)} karakter).")
                        return transcript
                    else:
                        return "(Audio tidak memuat percakapan atau suara ucapan)"
                except (httpx.TimeoutException, httpx.RequestError) as net_err:
                    logger.warning(f"Koneksi ke {model} timeout/error: {net_err}, mencoba model alternatif...")
                    last_error = str(net_err)
                    continue

        raise ValueError(f"Gagal melakukan transkripsi pada semua model: {last_error}")
