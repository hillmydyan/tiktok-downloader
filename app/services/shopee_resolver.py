import asyncio
import random
import httpx
import re
import json
from typing import Optional
from app.utils.logger import logger

class ShopeeResolver:
    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
    }

    _client: Optional[httpx.AsyncClient] = None
    _client_loop = None

    @classmethod
    def _get_client(cls) -> httpx.AsyncClient:
        current_loop = asyncio.get_running_loop()
        if cls._client is None or cls._client.is_closed or cls._client_loop is not current_loop:
            limits = httpx.Limits(max_connections=15, max_keepalive_connections=5)
            transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=2, limits=limits)
            cls._client = httpx.AsyncClient(
                transport=transport,
                follow_redirects=True,
                headers=cls.HEADERS,
                timeout=20.0,
            )
            cls._client_loop = current_loop
        return cls._client

    @classmethod
    async def resolve_full(cls, url: str) -> dict:
        """
        Mengurai link Shopee Video (baik shortlink id.shp.ee maupun sv.shopee.co.id)
        menjadi direct MP4 video URL, caption/judul, dan metadata.
        """
        logger.info(f"Resolving Shopee Video URL: {url}")
        
        try:
            # Jika URL sudah berupa direct vod mp4 susercontent
            if "susercontent.com" in url and ".mp4" in url:
                return {
                    "platform": "SHOPEE",
                    "video_url": url,
                    "music_url": None,
                    "title": "Direct Shopee Video Link"
                }

            client = cls._get_client()
            html = ""
            max_attempts = 3
            for attempt in range(1, max_attempts + 1):
                try:
                    response = await client.get(url)
                    response.raise_for_status()
                    html = response.text
                    break
                except Exception as req_err:
                    if attempt < max_attempts:
                        await asyncio.sleep(1.0 * attempt + random.uniform(0.3, 1.0))
                        continue
                    raise req_err

            # 1. Cari data di __NEXT_DATA__
            next_data_match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.DOTALL)
            if next_data_match:
                try:
                    data = json.loads(next_data_match.group(1))
                    media_info = data.get("props", {}).get("pageProps", {}).get("mediaInfo", {})
                    video_info = media_info.get("video", {})
                    
                    video_url = (
                        video_info.get("watermarkVideoUrl") or
                        video_info.get("videoUrl") or
                        video_info.get("url")
                    )
                    caption = video_info.get("caption", "").strip()
                    
                    if video_url:
                        logger.info(f"Berhasil meresolve Shopee Video: caption='{caption[:30]}...'")
                        return {
                            "platform": "SHOPEE",
                            "video_url": video_url,
                            "music_url": None,
                            "title": caption or "Shopee Video"
                        }
                except Exception as parse_err:
                    logger.warning(f"Gagal parse __NEXT_DATA__ Shopee: {parse_err}")

            # 2. Fallback Regex jika __NEXT_DATA__ tidak ada atau berubah struktur
            mp4_matches = re.findall(r'https://[^\s"\'<>]+\.vod\.susercontent\.com[^\s"\'<>]+\.mp4', html)
            if not mp4_matches:
                mp4_matches = re.findall(r'https?://[^\s"\'<>]+\.mp4[^\s"\'<>]*', html)
                
            if mp4_matches:
                video_url = mp4_matches[0].replace('\\u002F', '/')
                # Cari title / caption dari og:description atau <title>
                title_match = re.search(r'<meta property="og:description" content="([^"]+)"', html)
                if not title_match:
                    title_match = re.search(r'<title>([^<]+)</title>', html)
                caption = title_match.group(1).strip() if title_match else "Shopee Video"
                
                logger.info(f"Berhasil meresolve Shopee Video (via fallback regex): caption='{caption[:30]}...'")
                return {
                    "platform": "SHOPEE",
                    "video_url": video_url,
                    "music_url": None,
                    "title": caption
                }

            raise ValueError("Tidak dapat menemukan file video MP4 di halaman Shopee Video ini.")

        except Exception as e:
            logger.error(f"Failed to resolve Shopee URL {url}: {e}")
            raise ValueError(f"Gagal mengekstrak Shopee Video: {str(e)}")

    @classmethod
    async def resolve(cls, url: str) -> str:
        data = await cls.resolve_full(url)
        return data["video_url"]

