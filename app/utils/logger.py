import sys
import logging
import datetime
from app.config import settings

def setup_logger():
    log_filename = f"app_{datetime.date.today().strftime('%Y-%m-%d')}.log"
    log_filepath = settings.LOGS_DIR / log_filename

    handlers = [logging.FileHandler(log_filepath, encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
        force=True
    )
    return logging.getLogger("TikTokDownloader")

logger = setup_logger()
