import html as html_lib
import re
import time
import random
import httpx
import asyncio
from typing import Optional
from app.utils.logger import logger

class VideoResolver:
    _lock = None
    _lock_loop = None
    _client: Optional[httpx.AsyncClient] = None
    _client_loop = None
    _next_allowed_time = 0.0
    _tikwm_blocked_until = 0.0
    MIN_INTERVAL_SEC = 1.15

    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
    }

    @classmethod
    def _get_lock(cls) -> asyncio.Lock:
        """
        Mengembalikan asyncio.Lock yang terikat pada event loop yang sedang aktif.
        """
        current_loop = asyncio.get_running_loop()
        if cls._lock is None or cls._lock_loop is not current_loop:
            cls._lock = asyncio.Lock()
            cls._lock_loop = current_loop
        return cls._lock

    @classmethod
    def _get_client(cls) -> httpx.AsyncClient:
        current_loop = asyncio.get_running_loop()
        if cls._client is None or cls._client.is_closed or cls._client_loop is not current_loop:
            limits = httpx.Limits(max_connections=15, max_keepalive_connections=5)
            transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=2, limits=limits)
            cls._client = httpx.AsyncClient(
                transport=transport,
                timeout=18.0,
                headers=cls.HEADERS,
                follow_redirects=True,
            )
            cls._client_loop = current_loop
        return cls._client

    @classmethod
    async def _acquire_rate_slot(cls):
        """
        Menjadwalkan slot waktu request TikWM tanpa menahan Lock selama network I/O,
        ditambah random jitter agar beberapa komputer di satu IP publik tidak tabrakan.
        """
        lock = cls._get_lock()
        async with lock:
            now = time.monotonic()
            jitter = random.uniform(0.15, 0.45)
            scheduled = max(now, cls._next_allowed_time)
            wait_sec = scheduled - now
            cls._next_allowed_time = scheduled + cls.MIN_INTERVAL_SEC + jitter

        if wait_sec > 0:
            await asyncio.sleep(wait_sec)

    @classmethod
    async def _resolve_via_tikwm(cls, url: str) -> dict:
        api_url = "https://www.tikwm.com/api/"
        headers = {
            **cls.HEADERS,
            "Origin": "https://www.tikwm.com",
            "Referer": "https://www.tikwm.com/",
        }
        client = cls._get_client()
        max_attempts = 2
        last_error = "Tidak ada data video"

        for attempt in range(1, max_attempts + 1):
            await cls._acquire_rate_slot()
            try:
                response = await client.post(api_url, data={"url": url, "hd": 1}, headers=headers)
                if response.status_code == 403:
                    # IP atau request diblokir TikWM/Cloudflare: langsung cooldown 5 menit & alihkan ke fallback
                    cls._tikwm_blocked_until = time.monotonic() + 300.0
                    raise ValueError("TikWM mengembalikan 403 Forbidden (beralih ke server alternatif)")
                response.raise_for_status()
                data = response.json()
            except Exception as req_err:
                last_error = f"{type(req_err).__name__}: {req_err}"
                if "403" in last_error:
                    cls._tikwm_blocked_until = time.monotonic() + 300.0
                    raise ValueError(last_error)
                logger.warning(f"TikWM gagal (percobaan {attempt}/{max_attempts}): {last_error}")
                if attempt < max_attempts:
                    await asyncio.sleep(1.0 + random.uniform(0.3, 1.0))
                    continue
                raise ValueError(last_error)

            if data.get("code") == 0 and data.get("data"):
                item_data = data["data"]
                video_url = item_data.get("play", "") or item_data.get("wmplay", "") or item_data.get("hdplay", "")
                if video_url and video_url.startswith("//"):
                    video_url = "https:" + video_url
                elif video_url and video_url.startswith("/"):
                    video_url = "https://www.tikwm.com" + video_url

                music_url = item_data.get("music", "") or (item_data.get("music_info") or {}).get("play", "")
                if music_url and music_url.startswith("//"):
                    music_url = "https:" + music_url
                elif music_url and music_url.startswith("/"):
                    music_url = "https://www.tikwm.com" + music_url

                title = item_data.get("title", "")
                if not video_url and not music_url:
                    raise ValueError("Tidak ditemukan link video maupun audio dari TikWM.")
                return {"video_url": video_url, "music_url": music_url, "title": title}

            error_msg = data.get("msg", "Tidak ada data video")
            last_error = error_msg
            if "limit" in error_msg.lower() or "busy" in error_msg.lower() or data.get("code") == -1:
                if attempt < max_attempts:
                    await asyncio.sleep(1.2 + random.uniform(0.4, 1.2))
                    continue
            raise ValueError(f"TikWM error: {error_msg}")

        raise ValueError(last_error)

    @classmethod
    async def _resolve_via_savetik(cls, url: str) -> dict:
        client = cls._get_client()
        headers = {
            **cls.HEADERS,
            "Origin": "https://savetik.co",
            "Referer": "https://savetik.co/",
            "X-Requested-With": "XMLHttpRequest",
        }
        response = await client.post(
            "https://savetik.co/api/ajaxSearch",
            data={"q": url, "lang": "en"},
            headers=headers,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("status") != "ok" or not payload.get("data"):
            raise ValueError(f"SaveTik tidak mengembalikan data: {payload.get('mess') or payload.get('msg') or 'unknown'}")

        body = payload["data"]
        title_match = re.search(r"<h3>(.*?)</h3>", body, re.DOTALL)
        title = html_lib.unescape(re.sub(r"<[^>]+>", "", title_match.group(1))).strip() if title_match else ""

        anchors = re.findall(r'<a[^>]+href="(https?://[^"]+)"[^>]*>(.*?)</a>', body, re.DOTALL | re.IGNORECASE)
        video_url = ""
        hd_video_url = ""
        music_url = ""
        for href, label_html in anchors:
            href_clean = html_lib.unescape(href).strip()
            label = re.sub(r"<[^>]+>", " ", label_html).lower()
            if "mp3" in label:
                if not music_url:
                    music_url = href_clean
            elif "mp4 hd" in label:
                if not hd_video_url:
                    hd_video_url = href_clean
            elif "mp4" in label:
                if not video_url:
                    video_url = href_clean

        if not video_url:
            data_src_match = re.search(r'data-src="(https?://[^"]+)"', body)
            if data_src_match:
                video_url = html_lib.unescape(data_src_match.group(1)).strip()

        chosen_video = video_url or hd_video_url
        if not chosen_video and not music_url:
            raise ValueError("Link media tidak ditemukan pada respons SaveTik.")

        return {"video_url": chosen_video, "music_url": music_url or None, "title": title}

    @classmethod
    async def _resolve_via_tikmate(cls, url: str) -> dict:
        client = cls._get_client()
        headers = {
            **cls.HEADERS,
            "Origin": "https://tikmate.app",
            "Referer": "https://tikmate.app/",
        }
        response = await client.post(
            "https://api.tikmate.app/api/lookup",
            data={"url": url},
            headers=headers,
        )
        response.raise_for_status()
        data = response.json()
        if not data.get("success") or not data.get("token") or not data.get("id"):
            raise ValueError(f"TikMate gagal ekstrak: {data.get('message') or 'tidak ada token'}")

        video_url = f"https://tikmate.app/download/{data['token']}/{data['id']}.mp4"
        title = (data.get("desc") or "").strip()
        return {"video_url": video_url, "music_url": None, "title": title}

    @classmethod
    async def resolve_full(cls, url: str) -> dict:
        """
        Resolves a TikTok video page URL into direct video URL, music/audio URL, and title.
        Menggunakan multi-provider fallback (TikWM -> SaveTik -> TikMate) agar tetap berjalan
        meskipun salah satu server terkena 403 Forbidden atau rate-limit IP kantor.
        """
        logger.info(f"Resolving URL: {url}")

        try:
            if "tiktokcdn.com" in url or ".mp4" in url:
                return {
                    "video_url": url,
                    "music_url": None,
                    "title": "Direct Media Link"
                }

            providers = []
            if time.monotonic() >= cls._tikwm_blocked_until:
                providers.append(("TikWM", cls._resolve_via_tikwm))
            providers.append(("SaveTik", cls._resolve_via_savetik))
            providers.append(("TikMate", cls._resolve_via_tikmate))
            if time.monotonic() < cls._tikwm_blocked_until:
                # Tetap simpan TikWM sebagai cadangan terakhir jika seluruh alternatif gagal
                providers.append(("TikWM", cls._resolve_via_tikwm))

            errors = []
            for prov_name, resolver_fn in providers:
                try:
                    res = await resolver_fn(url)
                    logger.info(
                        f"Berhasil meresolve TikTok via {prov_name}: "
                        f"title='{(res.get('title') or '')[:30]}...', "
                        f"video={bool(res.get('video_url'))}, audio={bool(res.get('music_url'))}"
                    )
                    return res
                except Exception as prov_err:
                    err_txt = f"{prov_name}: {prov_err}"
                    errors.append(err_txt)
                    logger.warning(f"Resolver {err_txt}")

            raise ValueError(" | ".join(errors))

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
