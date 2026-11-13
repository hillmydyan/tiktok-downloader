import time
import httpx
import asyncio
from app.utils.logger import logger

class VideoResolver:
    _lock = None
    _lock_loop = None
    _last_request_time = 0.0
    MIN_INTERVAL_SEC = 1.4

    @classmethod
    def _get_lock(cls) -> asyncio.Lock:
        """
        Mengembalikan asyncio.Lock yang terikat pada event loop yang sedang aktif.
        Mencegah error 'Lock object is bound to a different event loop' saat menjalankan banyak batch.
        """
        current_loop = asyncio.get_running_loop()
        if cls._lock is None or cls._lock_loop is not current_loop:
            cls._lock = asyncio.Lock()
            cls._lock_loop = current_loop
        return cls._lock

    @classmethod
    async def resolve_full(cls, url: str) -> dict:
        """
        Resolves a TikTok video page URL into direct video URL, music/audio URL, and title.
        Returns:
            {
                "video_url": str,
                "music_url": str,
                "title": str
            }
        """
        logger.info(f"Resolving URL: {url}")
        
        try:
            if "tiktokcdn.com" in url or ".mp4" in url:
                return {
                    "video_url": url,
                    "music_url": None,
                    "title": "Direct Media Link"
                }
                
            api_url = "https://www.tikwm.com/api/"
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
                "Accept": "application/json, text/plain, */*",
            }
            
            max_attempts = 4
            last_error = "Tidak ada data video"

            for attempt in range(1, max_attempts + 1):
                lock = cls._get_lock()
                async with lock:
                    now = time.monotonic()
                    elapsed = now - cls._last_request_time
                    if elapsed < cls.MIN_INTERVAL_SEC:
                        await asyncio.sleep(cls.MIN_INTERVAL_SEC - elapsed)
                    
                    try:
                        transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=2)
                        async with httpx.AsyncClient(transport=transport, timeout=25.0, headers=headers, follow_redirects=True) as client:
                            response = await client.post(api_url, data={"url": url})
                            cls._last_request_time = time.monotonic()
                            response.raise_for_status()
                            data = response.json()
                    except Exception as req_err:
                        cls._last_request_time = time.monotonic()
                        last_error = f"{type(req_err).__name__}: {req_err}"
                        logger.warning(f"TikWM request gagal (percobaan {attempt}/{max_attempts}) untuk {url}: {last_error}")
                        if attempt < max_attempts:
                            await asyncio.sleep(1.5 * attempt)
                            continue
                        raise ValueError(f"Gagal menghubungi server ekstraksi TikTok: {last_error}")

                if data.get("code") == 0 and "data" in data and data["data"]:
                    item_data = data["data"]
                    video_url = item_data.get("play", "") or item_data.get("wmplay", "")
                    if video_url and video_url.startswith("//"):
                        video_url = "https:" + video_url
                    elif video_url and video_url.startswith("/"):
                        video_url = "https://www.tikwm.com" + video_url
                        
                    music_url = item_data.get("music", "")
                    if music_url and music_url.startswith("//"):
                        music_url = "https:" + music_url
                    elif music_url and music_url.startswith("/"):
                        music_url = "https://www.tikwm.com" + music_url
                        
                    title = item_data.get("title", "")
                    
                    if not video_url and not music_url:
                        raise ValueError("Tidak ditemukan link video maupun audio dari URL ini.")
                        
                    logger.info(f"Berhasil meresolve TikTok: title='{title[:30]}...', video={bool(video_url)}, audio={bool(music_url)}")
                    return {
                        "video_url": video_url,
                        "music_url": music_url,
                        "title": title
                    }
                else:
                    error_msg = data.get("msg", "Tidak ada data video")
                    last_error = error_msg
                    # Jika terkena rate limit TikWM (Free Api Limit), tunggu dan coba lagi
                    if "limit" in error_msg.lower() or data.get("code") == -1:
                        logger.warning(f"TikWM rate limit / busy (percobaan {attempt}/{max_attempts}): {error_msg}, menunggu...")
                        if attempt < max_attempts:
                            await asyncio.sleep(1.8 * attempt)
                            continue
                    raise ValueError(f"Gagal ekstrak TikTok: {error_msg}")

            raise ValueError(f"Gagal ekstrak TikTok setelah {max_attempts} percobaan: {last_error}")
            
        except Exception as e:
            logger.error(f"Failed to resolve {url}: {e}")
            raise ValueError(f"Unable to resolve video resource: {str(e)}")

    @classmethod
    async def resolve(cls, url: str) -> str:
        """
        Backward-compatibility: returns direct MP4 URL.
        """
        data = await cls.resolve_full(url)
        return data["video_url"]
