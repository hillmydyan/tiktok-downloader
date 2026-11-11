from app.services.video_resolver import VideoResolver
from app.services.shopee_resolver import ShopeeResolver
from app.utils.logger import logger

class MediaResolver:
    @staticmethod
    def detect_platform(url: str) -> str:
        u = url.lower().strip()
        if "shp.ee" in u or "shopee.co" in u or "susercontent.com" in u:
            return "SHOPEE"
        return "TIKTOK"

    @classmethod
    async def resolve_full(cls, url: str, platform: str = None) -> dict:
        url = url.strip()
        target_platform = platform if platform in ["TIKTOK", "SHOPEE"] else cls.detect_platform(url)

        if target_platform == "SHOPEE":
            logger.info(f"Menggunakan ShopeeResolver untuk: {url}")
            return await ShopeeResolver.resolve_full(url)
        else:
            logger.info(f"Menggunakan TikTokResolver untuk: {url}")
            res = await VideoResolver.resolve_full(url)
            res["platform"] = "TIKTOK"
            return res

    @classmethod
    async def resolve(cls, url: str, platform: str = None) -> str:
        data = await cls.resolve_full(url, platform)
        return data["video_url"]

