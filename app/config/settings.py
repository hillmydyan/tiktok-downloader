import os
from pathlib import Path

# Base paths
BASE_DIR = Path.home() / "TikTokDownloader"
DOWNLOADS_DIR = BASE_DIR / "downloads"
BATCHES_DIR = DOWNLOADS_DIR / "batches"
COMPLETED_DIR = DOWNLOADS_DIR / "completed"
LOGS_DIR = BASE_DIR / "logs"
DB_DIR = BASE_DIR / "database"

# Ensure directories exist
for directory in [DOWNLOADS_DIR, BATCHES_DIR, COMPLETED_DIR, LOGS_DIR, DB_DIR]:
    directory.mkdir(parents=True, exist_ok=True)

DB_PATH = DB_DIR / "app.db"

# Settings
DEFAULT_CONCURRENT_DOWNLOADS = 3
DEFAULT_MAX_RETRY = 3
