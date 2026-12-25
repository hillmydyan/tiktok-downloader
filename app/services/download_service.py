import asyncio
import random
import httpx
from pathlib import Path
from typing import Optional
from app.utils.logger import logger
import aiofiles

class DownloadService:
    _client: Optional[httpx.AsyncClient] = None
    _client_loop = None

    @classmethod
    def _get_client(cls) -> httpx.AsyncClient:
        current_loop = asyncio.get_running_loop()
        if cls._client is None or cls._client.is_closed or cls._client_loop is not current_loop:
            timeout_cfg = httpx.Timeout(120.0, connect=12.0, read=45.0)
            limits = httpx.Limits(max_connections=20, max_keepalive_connections=10)
            transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=2, limits=limits)
            cls._client = httpx.AsyncClient(
                transport=transport,
                timeout=timeout_cfg,
                follow_redirects=True,
            )
            cls._client_loop = current_loop
        return cls._client

    @classmethod
    async def download_file(cls, url: str, dest_path: Path, progress_callback=None) -> bool:
        """
        Downloads a file from URL to dest_path.
        Calls progress_callback with (downloaded_bytes, total_bytes) if provided.
        Uses shared IPv4 connection pool and automatic jittered retry to avoid ISP/CDN stalls.
        """
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "*/*",
        }
        url_low = url.lower()
        if "tikmate" in url_low:
            headers["Referer"] = "https://tikmate.app/"
        elif "snapcdn" in url_low or "savetik" in url_low:
            headers["Referer"] = "https://savetik.co/"
        elif "tiktok" in url_low:
            headers["Referer"] = "https://www.tiktok.com/"
        elif "shopee" in url_low or "susercontent" in url_low:
            headers["Referer"] = "https://sv.shopee.co.id/"

        max_attempts = 4
        client = cls._get_client()

        for attempt in range(1, max_attempts + 1):
            try:
                async with client.stream("GET", url, headers=headers) as response:
                    response.raise_for_status()
                    total_bytes = int(response.headers.get("Content-Length", 0))
                    downloaded_bytes = 0

                    async with aiofiles.open(dest_path, "wb") as f:
                        async for chunk in response.aiter_bytes(chunk_size=131072):
                            await f.write(chunk)
                            downloaded_bytes += len(chunk)
                            if progress_callback:
                                progress_callback(downloaded_bytes, total_bytes)
                return True
            except Exception as e:
                err_msg = f"{type(e).__name__}: {e}".strip(": ")
                logger.warning(f"Download attempt {attempt}/{max_attempts} failed for {url}: {err_msg}")
                if dest_path.exists():
                    dest_path.unlink(missing_ok=True)
                if attempt < max_attempts:
                    await asyncio.sleep(1.2 * attempt + random.uniform(0.3, 1.4))
                    continue
                logger.error(f"Download error for {url}: {err_msg}")
                raise RuntimeError(f"Gagal mengunduh media ({err_msg})") from e
