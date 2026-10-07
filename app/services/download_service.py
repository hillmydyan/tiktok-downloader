import httpx
from pathlib import Path
from app.utils.logger import logger
import aiofiles

class DownloadService:
    @staticmethod
    async def download_file(url: str, dest_path: Path, progress_callback=None) -> bool:
        """
        Downloads a file from URL to dest_path.
        Calls progress_callback with (downloaded_bytes, total_bytes) if provided.
        """
        try:
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            async with httpx.AsyncClient(timeout=30.0, headers=headers) as client:
                async with client.stream("GET", url) as response:
                    response.raise_for_status()
                    total_bytes = int(response.headers.get("Content-Length", 0))
                    downloaded_bytes = 0
                    
                    async with aiofiles.open(dest_path, "wb") as f:
                        async for chunk in response.aiter_bytes(chunk_size=8192):
                            await f.write(chunk)
                            downloaded_bytes += len(chunk)
                            if progress_callback:
                                progress_callback(downloaded_bytes, total_bytes)
            return True
        except Exception as e:
            logger.error(f"Download error for {url}: {e}")
            if dest_path.exists():
                dest_path.unlink() # Clean up partial file
            raise e
