import sys
import os
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon
import ctypes
from app.ui.main_window import MainWindow
from app.database.database import init_db
from app.utils.logger import logger

def main():
    logger.info("Starting TikTok Downloader Application")
    init_db()
    logger.info("Database initialized")
    
    app = QApplication(sys.argv)
    
    if hasattr(sys, '_MEIPASS'):
        icon_path = str(Path(sys._MEIPASS) / "app" / "ui" / "icons.ico")
    else:
        icon_path = str(Path(__file__).resolve().parent / "ui" / "icons.ico")
    app.setWindowIcon(QIcon(icon_path))
    
    # Fix for Windows Taskbar icon
    try:
        myappid = 'kurma.tiktok.downloader.1.0'
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
    except Exception:
        pass

    window = MainWindow()
    window.setWindowIcon(QIcon(icon_path))
    window.show()
    
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
