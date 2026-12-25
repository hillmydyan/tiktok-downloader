from app.database.database import SessionLocal
from app.database.models import Setting
from app.utils.logger import logger

class SettingsService:
    @staticmethod
    def get_setting(key: str, default: str = "") -> str:
        """
        Mengambil nilai setting berdasarkan key dari database SQLite.
        """
        db = SessionLocal()
        try:
            setting = db.query(Setting).filter(Setting.key == key).first()
            if setting and setting.value is not None:
                return setting.value
            return default
        except Exception as e:
            logger.error(f"Error saat membaca setting {key}: {e}")
            return default
        finally:
            db.close()

    @staticmethod
    def set_setting(key: str, value: str):
        """
        Menyimpan atau memperbarui nilai setting di database SQLite.
        """
        db = SessionLocal()
        try:
            setting = db.query(Setting).filter(Setting.key == key).first()
            if setting:
                setting.value = value
            else:
                setting = Setting(key=key, value=value)
                db.add(setting)
            db.commit()
            logger.info(f"Setting {key} berhasil diperbarui.")
        except Exception as e:
            db.rollback()
            logger.error(f"Error saat menyimpan setting {key}: {e}")
            raise e
        finally:
            db.close()

    @classmethod
    def get_gemini_api_key(cls) -> str:
        return cls.get_setting("gemini_api_key", "").strip()

    @classmethod
    def set_gemini_api_key(cls, key: str):
        cls.set_setting("gemini_api_key", key.strip())

    @classmethod
    def get_api_provider(cls) -> str:
        val = cls.get_setting("api_provider", "AUTO").strip().upper()
        return val if val in {"AUTO", "9ROUTER", "GEMINI"} else "AUTO"

    @classmethod
    def set_api_provider(cls, provider: str):
        val = (provider or "AUTO").strip().upper()
        if val not in {"AUTO", "9ROUTER", "GEMINI"}:
            val = "AUTO"
        cls.set_setting("api_provider", val)

    @classmethod
    def get_nine_router_base_url(cls) -> str:
        val = cls.get_setting("nine_router_base_url", "http://localhost:20128/v1").strip()
        return val or "http://localhost:20128/v1"

    @classmethod
    def set_nine_router_base_url(cls, url: str):
        cleaned = (url or "").strip().rstrip("/")
        if not cleaned:
            cleaned = "http://localhost:20128/v1"
        cls.set_setting("nine_router_base_url", cleaned)

    @classmethod
    def get_nine_router_model(cls) -> str:
        return cls.get_setting("nine_router_model", "").strip()

    @classmethod
    def set_nine_router_model(cls, model: str):
        cls.set_setting("nine_router_model", (model or "").strip())

    @classmethod
    def resolve_active_provider(cls, api_key: str = None, provider: str = None) -> str:
        """
        Menentukan provider aktif ('9ROUTER' atau 'GEMINI') berdasarkan pilihan user atau prefix API key.
        """
        chosen = (provider or cls.get_api_provider()).upper()
        if chosen in {"9ROUTER", "GEMINI"}:
            return chosen
        key = (api_key if api_key is not None else cls.get_gemini_api_key()).strip()
        first_key = key.split(",")[0].strip() if key else ""
        if first_key.startswith("AIza"):
            return "GEMINI"
        if first_key.startswith("sk-"):
            return "9ROUTER"
        return "9ROUTER" if cls.get_setting("nine_router_base_url", "") else "GEMINI"

    @classmethod
    def get_download_mode(cls) -> str:
        return cls.get_setting("download_mode", "VIDEO").strip()

    @classmethod
    def set_download_mode(cls, mode: str):
        cls.set_setting("download_mode", mode.strip())

