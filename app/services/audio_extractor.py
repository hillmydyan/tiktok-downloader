import subprocess
import asyncio
from pathlib import Path
from app.utils.logger import logger

class AudioExtractor:
    _ffmpeg_exe = None

    @classmethod
    def get_ffmpeg_exe(cls) -> str:
        if cls._ffmpeg_exe:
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
        Mengekstrak audio MP3 dari file video MP4 menggunakan FFmpeg secara asinkron.
        """
        ffmpeg_exe = cls.get_ffmpeg_exe()
        if not video_path.exists():
            raise FileNotFoundError(f"File video tidak ditemukan: {video_path}")

        output_audio_path.parent.mkdir(parents=True, exist_ok=True)
        if output_audio_path.exists():
            output_audio_path.unlink()

        cmd = [
            ffmpeg_exe,
            "-y",
            "-i", str(video_path),
            "-vn",
            "-acodec", "libmp3lame",
            "-q:a", "2",
            str(output_audio_path)
        ]

        logger.info(f"Mengekstrak audio MP3 dari video: {video_path.name} -> {output_audio_path.name}")
        
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await proc.communicate()

        if proc.returncode != 0:
            err_msg = stderr.decode("utf-8", errors="replace")
            logger.error(f"Gagal ekstrak audio FFmpeg (code {proc.returncode}): {err_msg}")
            raise RuntimeError(f"Gagal mengekstrak audio: {err_msg[:200]}")

        if not output_audio_path.exists() or output_audio_path.stat().st_size == 0:
            raise RuntimeError("Hasil ekstraksi audio kosong atau tidak ditemukan.")

        logger.info(f"Ekstraksi audio sukses: {output_audio_path.name} ({output_audio_path.stat().st_size} bytes)")
        return output_audio_path

