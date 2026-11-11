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
    def get_download_mode(cls) -> str:
        return cls.get_setting("download_mode", "COMPLETE").strip()

    @classmethod
    def set_download_mode(cls, mode: str):
        cls.set_setting("download_mode", mode.strip())

