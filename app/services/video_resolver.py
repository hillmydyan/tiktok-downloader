import httpx
import asyncio
from app.utils.logger import logger

class VideoResolver:
    _lock = asyncio.Lock()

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
                
            # Menggunakan API pihak ketiga (TikWM) untuk mengekstrak data video dan audio
            api_url = "https://www.tikwm.com/api/"
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
            
            async with cls._lock:
                await asyncio.sleep(1.0) # Jeda aman rate limit 1 req/sec TikWM
                async with httpx.AsyncClient(timeout=20.0, headers=headers) as client:
                    response = await client.post(api_url, data={"url": url})
                    response.raise_for_status()
                    data = response.json()
                
                if data.get("code") == 0 and "data" in data:
                    item_data = data["data"]
                    video_url = item_data.get("play", "")
                    if video_url and video_url.startswith("//"):
                        video_url = "https:" + video_url
                        
                    music_url = item_data.get("music", "")
                    if music_url and music_url.startswith("//"):
                        music_url = "https:" + music_url
                        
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
                    raise ValueError(f"Gagal ekstrak TikTok: {error_msg}")
            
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
