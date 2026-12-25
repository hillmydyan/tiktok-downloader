import sys
import subprocess
import asyncio
from pathlib import Path
from app.utils.logger import logger

class AudioExtractor:
    _ffmpeg_exe = None

    @classmethod
    def get_ffmpeg_exe(cls) -> str:
        if cls._ffmpeg_exe and Path(cls._ffmpeg_exe).exists():
            return cls._ffmpeg_exe
            
        try:
            import imageio_ffmpeg
            exe = imageio_ffmpeg.get_ffmpeg_exe()
            if exe and Path(exe).exists():
                cls._ffmpeg_exe = exe
                return exe
        except Exception as e:
            logger.warning(f"imageio_ffmpeg tidak tersedia: {e}")

        import shutil
        sys_ffmpeg = shutil.which("ffmpeg")
        if sys_ffmpeg:
            cls._ffmpeg_exe = sys_ffmpeg
            return sys_ffmpeg

        raise RuntimeError("FFmpeg tidak ditemukan di sistem untuk melakukan ekstraksi audio.")

    @classmethod
    async def extract_audio(cls, video_path: Path, output_audio_path: Path) -> Path:
        """
        Mengekstrak audio MP3 dari file video MP4/media menggunakan FFmpeg secara asinkron.
        Aman untuk GUI PyInstaller (tanpa memunculkan jendela console).
        """
        ffmpeg_exe = cls.get_ffmpeg_exe()
        if not video_path.exists():
            raise FileNotFoundError(f"File sumber tidak ditemukan: {video_path}")

        output_audio_path.parent.mkdir(parents=True, exist_ok=True)
        if output_audio_path.exists():
            output_audio_path.unlink()

        cmd = [
            ffmpeg_exe,
            "-y",
            "-i", str(video_path),
            "-vn",
            "-acodec", "libmp3lame",
            "-q:a", "4",
            str(output_audio_path)
        ]

        logger.info(f"Mengekstrak audio MP3 dari media: {video_path.name} -> {output_audio_path.name}")
        
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

        res = await asyncio.to_thread(
            subprocess.run,
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags
        )

        if res.returncode != 0:
            err_msg = res.stderr.decode("utf-8", errors="replace")
            logger.error(f"Gagal ekstrak audio FFmpeg (code {res.returncode}): {err_msg}")
            raise RuntimeError(f"Gagal mengekstrak audio: {err_msg[:200]}")

        if not output_audio_path.exists() or output_audio_path.stat().st_size == 0:
            raise RuntimeError("Hasil ekstraksi audio kosong atau tidak ditemukan.")

        logger.info(f"Ekstraksi audio sukses: {output_audio_path.name} ({output_audio_path.stat().st_size} bytes)")
        return output_audio_path

    @classmethod
    async def extract_audio_for_stt(cls, source_media_path: Path, output_audio_path: Path) -> Path:
        """
        Mengekstrak/mengompresi audio khusus untuk Speech-to-Text (Gemini API):
        Mono (-ac 1), 16kHz (-ar 16000), 32kbps (-b:a 32k).
        Ukuran file ~80-85% lebih kecil (hanya ~240KB/menit) sehingga upload multi-user sangat cepat & bebas timeout.
        """
        ffmpeg_exe = cls.get_ffmpeg_exe()
        if not source_media_path.exists():
            raise FileNotFoundError(f"File sumber tidak ditemukan: {source_media_path}")

        output_audio_path.parent.mkdir(parents=True, exist_ok=True)
        if output_audio_path.exists():
            output_audio_path.unlink()

        cmd = [
            ffmpeg_exe,
            "-y",
            "-i", str(source_media_path),
            "-vn",
            "-ac", "1",
            "-ar", "16000",
            "-acodec", "libmp3lame",
            "-b:a", "32k",
            str(output_audio_path)
        ]

        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

        res = await asyncio.to_thread(
            subprocess.run,
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags
        )

        if res.returncode != 0:
            err_msg = res.stderr.decode("utf-8", errors="replace")
            logger.error(f"Gagal kompres audio STT FFmpeg (code {res.returncode}): {err_msg}")
            raise RuntimeError(f"Gagal menyiapkan audio transkripsi: {err_msg[:200]}")

        if not output_audio_path.exists() or output_audio_path.stat().st_size == 0:
            raise RuntimeError("Hasil kompresi audio STT kosong.")

        logger.info(
            f"Audio STT siap: {output_audio_path.name} "
            f"({output_audio_path.stat().st_size // 1024} KB dari {source_media_path.stat().st_size // 1024} KB)"
        )
        return output_audio_path

