import asyncio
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
        Uses IPv4 transport and automatic retry to avoid ISP IPv6 stalls/timeouts.
        """
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            "Accept": "*/*",
        }
        if "tiktok" in url.lower():
            headers["Referer"] = "https://www.tiktok.com/"
        elif "shopee" in url.lower() or "susercontent" in url.lower():
            headers["Referer"] = "https://sv.shopee.co.id/"

        max_attempts = 3
        last_err = None

        for attempt in range(1, max_attempts + 1):
            try:
                timeout_cfg = httpx.Timeout(120.0, connect=15.0, read=60.0)
                transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=2)
                async with httpx.AsyncClient(
                    transport=transport,
                    timeout=timeout_cfg,
                    headers=headers,
                    follow_redirects=True,
                ) as client:
                    async with client.stream("GET", url) as response:
                        response.raise_for_status()
                        total_bytes = int(response.headers.get("Content-Length", 0))
                        downloaded_bytes = 0

                        async with aiofiles.open(dest_path, "wb") as f:
                            async for chunk in response.aiter_bytes(chunk_size=65536):
                                await f.write(chunk)
                                downloaded_bytes += len(chunk)
                                if progress_callback:
                                    progress_callback(downloaded_bytes, total_bytes)
                return True
            except Exception as e:
                err_msg = f"{type(e).__name__}: {e}".strip(": ")
                last_err = e
                logger.warning(f"Download attempt {attempt}/{max_attempts} failed for {url}: {err_msg}")
                if dest_path.exists():
                    dest_path.unlink(missing_ok=True)
                if attempt < max_attempts:
                    await asyncio.sleep(1.5 * attempt)
                    continue
                logger.error(f"Download error for {url}: {err_msg}")
                raise RuntimeError(f"Gagal mengunduh media ({err_msg})") from e
