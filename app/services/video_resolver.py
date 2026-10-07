import httpx
import asyncio
from app.utils.logger import logger

class VideoResolver:
    @staticmethod
    async def resolve(url: str) -> str:
        """
        Resolves a TikTok video page URL into a direct downloadable MP4 URL.
        """
        logger.info(f"Resolving URL: {url}")
        
        try:
            if "tiktokcdn.com" in url or ".mp4" in url:
                return url
                
            # Menggunakan API pihak ketiga (TikWM) untuk mengekstrak URL asli video MP4
            api_url = "https://www.tikwm.com/api/"
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
            
            async with httpx.AsyncClient(timeout=15.0, headers=headers) as client:
                response = await client.post(api_url, data={"url": url})
                response.raise_for_status()
                data = response.json()
                
                if data.get("code") == 0 and "data" in data and "play" in data["data"]:
                    direct_mp4_url = data["data"]["play"]
                    if direct_mp4_url.startswith("//"):
                        direct_mp4_url = "https:" + direct_mp4_url
                    logger.info(f"Berhasil meresolve URL menjadi: {direct_mp4_url[:50]}...")
                    return direct_mp4_url
                else:
                    error_msg = data.get("msg", "Tidak ada data video")
                    raise ValueError(f"Gagal ekstrak video: {error_msg}")
            
        except Exception as e:
            logger.error(f"Failed to resolve {url}: {e}")
            raise ValueError(f"Unable to resolve video resource: {str(e)}")
