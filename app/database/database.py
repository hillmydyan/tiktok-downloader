from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.config import settings
from app.database.models import Base

db_url = f"sqlite:///{settings.DB_PATH.as_posix()}"
engine = create_engine(db_url, echo=False)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, expire_on_commit=False)

def init_db():
    from app.utils.logger import logger
    try:
        Base.metadata.create_all(bind=engine)
    except Exception as e:
        logger.warning(f"Tabel mungkin sudah ada: {e}")

    # Otomatis migrasi kolom jika database lama belum memiliki kolom baru
    import sqlite3
    try:
        conn = sqlite3.connect(settings.DB_PATH)
        cursor = conn.cursor()
        
        # Cek kolom di batches
        cursor.execute("PRAGMA table_info(batches)")
        batch_cols = [r[1] for r in cursor.fetchall()]
        if "download_mode" not in batch_cols:
            cursor.execute("ALTER TABLE batches ADD COLUMN download_mode VARCHAR DEFAULT 'COMPLETE'")
            logger.info("Migrasi DB: Kolom 'download_mode' berhasil ditambahkan ke tabel batches.")
        if "platform" not in batch_cols:
            cursor.execute("ALTER TABLE batches ADD COLUMN platform VARCHAR DEFAULT 'TIKTOK'")
            logger.info("Migrasi DB: Kolom 'platform' berhasil ditambahkan ke tabel batches.")

        # Cek kolom di download_items
        cursor.execute("PRAGMA table_info(download_items)")
        item_cols = [r[1] for r in cursor.fetchall()]
        new_item_cols = {
            "platform": "VARCHAR DEFAULT 'TIKTOK'",
            "video_title": "VARCHAR",
            "video_path": "VARCHAR",
            "audio_path": "VARCHAR",
            "transcript_path": "VARCHAR",
            "transcript_text": "TEXT"
        }
        for col_name, col_type in new_item_cols.items():
            if col_name not in item_cols:
                cursor.execute(f"ALTER TABLE download_items ADD COLUMN {col_name} {col_type}")
                logger.info(f"Migrasi DB: Kolom '{col_name}' berhasil ditambahkan ke tabel download_items.")

        # Pastikan default provider & base URL 9Router tersedia (tanpa menyimpan API key rahasia di kode)
        cursor.execute("SELECT value FROM settings WHERE key = 'api_provider'")
        if not cursor.fetchone():
            cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('api_provider', 'AUTO')")
        cursor.execute("SELECT value FROM settings WHERE key = 'nine_router_base_url'")
        if not cursor.fetchone():
            cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('nine_router_base_url', 'http://localhost:20128/v1')")
                
        conn.commit()
        conn.close()
    except Exception as e:
        logger.warning(f"Migrasi DB skip / sudah up-to-date: {e}")

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
