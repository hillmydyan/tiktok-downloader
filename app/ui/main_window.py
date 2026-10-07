import sys
import asyncio
from pathlib import Path
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, 
    QFileDialog, QMessageBox, QProgressBar, QLineEdit, QFrame, QGroupBox, QPlainTextEdit, QGridLayout
)
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFont, QIcon, QColor

from app.services.excel_service import ExcelService
from app.core.batch_manager import BatchManager
from app.database.database import SessionLocal
from app.database.models import Batch
from app.config import settings

class BatchWorker(QThread):
    finished_signal = Signal(int)
    error_signal = Signal(str)

    def __init__(self, batch_id):
        super().__init__()
        self.batch_id = batch_id
        
    def run(self):
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            
            manager = BatchManager()
            loop.run_until_complete(manager.start_batch(self.batch_id))
            
            self.finished_signal.emit(self.batch_id)
        except Exception as e:
            self.error_signal.emit(str(e))
        finally:
            loop.close()

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Kurma TikTok Downloader")
        self.resize(900, 750)
        
        # Apply Global Style (Dark Theme)
        self.setStyleSheet("""
            QMainWindow {
                background-color: #0f172a;
                color: #f8fafc;
            }
            QLabel {
                color: #e2e8f0;
                font-family: 'Segoe UI', sans-serif;
            }
            QGroupBox {
                background-color: #1e293b;
                border-radius: 8px;
                border: 1px solid #334155;
                margin-top: 15px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 3px;
                color: #94a3b8;
                font-weight: bold;
            }
            QLineEdit {
                background-color: #0f172a;
                border: 1px solid #334155;
                border-radius: 4px;
                padding: 8px;
                color: #f8fafc;
            }
            QPushButton {
                background-color: #334155;
                color: #f8fafc;
                border: none;
                border-radius: 4px;
                padding: 8px 16px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #475569;
            }
            QPushButton#primaryButton {
                background-color: #0284c7;
                font-size: 14px;
                padding: 12px;
            }
            QPushButton#primaryButton:hover {
                background-color: #0369a1;
            }
            QPushButton#primaryButton:disabled {
                background-color: #0f172a;
                color: #64748b;
                border: 1px solid #334155;
            }
            QPlainTextEdit {
                background-color: #0B1120;
                color: #10b981;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 10px;
                font-family: 'Consolas', monospace;
            }
        """)

        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(30, 30, 30, 30)
        main_layout.setSpacing(20)

        # Header Section
        header_layout = QHBoxLayout()
        title_layout = QVBoxLayout()
        title_label = QLabel("kurma tiktok downloader")
        title_label.setStyleSheet("font-size: 26px; font-weight: bold; color: #ffffff;")
        subtitle_label = QLabel("Unduh video TikTok tanpa watermark secara instan via tautan tunggal atau file batch Excel.")
        subtitle_label.setStyleSheet("color: #94a3b8;")
        title_layout.addWidget(title_label)
        title_layout.addWidget(subtitle_label)
        
        path_group = QFrame()
        path_group.setStyleSheet("background-color: #1e293b; border-radius: 8px; border: 1px solid #334155; padding: 10px;")
        path_layout = QVBoxLayout(path_group)
        path_layout.setContentsMargins(15, 10, 15, 10)
        path_label_title = QLabel("Lokasi Penyimpanan:")
        path_label_title.setStyleSheet("color: #94a3b8; font-size: 11px; border: none;")
        self.path_label = QLabel(str(Path(settings.DOWNLOADS_DIR).resolve()))
        self.path_label.setStyleSheet("color: #f1f5f9; font-weight: bold; border: none;")
        path_layout.addWidget(path_label_title)
        path_layout.addWidget(self.path_label)

        header_layout.addLayout(title_layout)
        header_layout.addStretch()
        header_layout.addWidget(path_group)
        main_layout.addLayout(header_layout)

        # Input Section
        input_layout = QHBoxLayout()
        
        # Single Link
        single_group = QGroupBox("INPUT LINK")
        single_layout = QVBoxLayout(single_group)
        single_layout.setContentsMargins(15, 25, 15, 15)
        single_input_layout = QHBoxLayout()
        self.single_url_input = QLineEdit()
        self.single_url_input.setPlaceholderText("https://www.tiktok.com/@username/video/...")
        
        btn_paste = QPushButton("Paste")
        btn_paste.clicked.connect(self.paste_link)
        
        single_input_layout.addWidget(self.single_url_input)
        single_input_layout.addWidget(btn_paste)
        
        single_help = QLabel("Masukkan tautan VT yang valid lalu tekan Start Download.")
        single_help.setStyleSheet("color: #94a3b8; font-size: 11px;")
        
        single_layout.addLayout(single_input_layout)
        single_layout.addWidget(single_help)
        input_layout.addWidget(single_group)

        # Bulk Excel
        bulk_group = QGroupBox("IMPORT EXCEL")
        bulk_layout = QVBoxLayout(bulk_group)
        bulk_layout.setContentsMargins(15, 25, 15, 15)
        bulk_input_layout = QHBoxLayout()
        
        self.bulk_path_input = QLineEdit()
        self.bulk_path_input.setReadOnly(True)
        self.bulk_path_input.setPlaceholderText("Pilih file excel (.xlsx)...")
        
        btn_browse = QPushButton("Browse")
        btn_browse.clicked.connect(self.upload_excel)
        
        btn_clear = QPushButton("X")
        btn_clear.clicked.connect(self.clear_excel)
        btn_clear.setFixedWidth(40)
        
        bulk_input_layout.addWidget(self.bulk_path_input)
        bulk_input_layout.addWidget(btn_browse)
        bulk_input_layout.addWidget(btn_clear)
        
        bulk_help = QLabel("Kolom format Excel: kolom pertama berisi daftar link URL.")
        bulk_help.setStyleSheet("color: #94a3b8; font-size: 11px;")
        
        bulk_layout.addLayout(bulk_input_layout)
        bulk_layout.addWidget(bulk_help)
        input_layout.addWidget(bulk_group)
        
        main_layout.addLayout(input_layout)

        # Start Button
        self.btn_start = QPushButton("START DOWNLOAD")
        self.btn_start.setObjectName("primaryButton")
        self.btn_start.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start.clicked.connect(self.start_download)
        main_layout.addWidget(self.btn_start)

        # Status row
        status_frame = QFrame()
        status_frame.setStyleSheet("background-color: #0B1120; border: 1px solid #334155; border-radius: 8px;")
        status_layout = QHBoxLayout(status_frame)
        status_layout.setContentsMargins(15, 10, 15, 10)
        
        status_title = QLabel("STATUS:")
        status_title.setStyleSheet("font-weight: bold; border: none;")
        self.status_badge = QLabel("READY")
        self.status_badge.setStyleSheet("background-color: #064e3b; color: #34d399; padding: 4px 12px; border-radius: 4px; font-weight: bold; border: none;")
        
        self.status_text = QLabel("Sistem siap. Silakan input link atau import excel.")
        self.status_text.setStyleSheet("color: #94a3b8; border: none;")
        
        self.lbl_stats = QLabel("Antrean: 0   Berhasil: 0   Gagal: 0")
        self.lbl_stats.setStyleSheet("color: #94a3b8; font-weight: bold; border: none;")
        
        status_layout.addWidget(status_title)
        status_layout.addWidget(self.status_badge)
        status_layout.addSpacing(15)
        status_layout.addWidget(self.status_text)
        status_layout.addStretch()
        status_layout.addWidget(self.lbl_stats)
        
        main_layout.addWidget(status_frame)

        # Log Section
        log_header_layout = QHBoxLayout()
        log_title = QLabel("LOG APP")
        log_title.setStyleSheet("font-weight: bold; color: #94a3b8;")
        
        btn_clear_log = QPushButton("Bersihkan")
        btn_clear_log.setStyleSheet("background: transparent; color: #0ea5e9; border: none; font-weight: normal;")
        btn_clear_log.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear_log.clicked.connect(lambda: self.log_text.clear())
        
        log_header_layout.addWidget(log_title)
        log_header_layout.addStretch()
        log_header_layout.addWidget(btn_clear_log)
        
        main_layout.addLayout(log_header_layout)
        
        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        main_layout.addWidget(self.log_text)
        
        self.log("SISTEM", "Memulai mesin kurma tiktok downloader v1.0...")
        self.log("MODUL", "Pengurai metadata TikTok siap digunakan (No-Watermark engine active).")
        self.log("STATUS", f"Direktori tujuan terdeteksi: {Path(settings.DOWNLOADS_DIR).resolve()}")
        self.log("READY", "Menunggu input pengguna...")

        self.current_batch = None
        self.worker = None
        self.excel_path = None

    def log(self, tag, message):
        from datetime import datetime
        time_str = datetime.now().strftime("%H:%M:%S")
        self.log_text.appendPlainText(f"[{time_str}] [{tag}] {message}")

    def paste_link(self):
        clipboard = QApplication.clipboard()
        self.single_url_input.setText(clipboard.text())
        
    def clear_excel(self):
        self.excel_path = None
        self.bulk_path_input.clear()
        self.log("INFO", "Excel dibersihkan.")

    def upload_excel(self):
        file_name, _ = QFileDialog.getOpenFileName(self, "Open Excel File", "", "Excel Files (*.xlsx *.csv)")
        if file_name:
            self.excel_path = file_name
            self.bulk_path_input.setText(Path(file_name).name)
            self.log("INFO", f"Excel dimuat: {file_name}")
            # Hapus single link jika ada agar tidak bentrok
            self.single_url_input.clear()

    def start_download(self):
        url = self.single_url_input.text().strip()
        manager = BatchManager()
        
        try:
            if self.excel_path:
                self.log("PROCESS", f"Membuat antrean dari file Excel: {Path(self.excel_path).name}")
                self.current_batch = manager.create_batch_from_excel(self.excel_path)
            elif url:
                self.log("PROCESS", "Membuat antrean dari tautan tunggal...")
                self.current_batch = manager.create_batch_from_single_url(url)
            else:
                QMessageBox.warning(self, "Peringatan", "Harap masukkan URL atau pilih file Excel.")
                return
                
            if self.current_batch.valid_count > 0:
                self.lbl_stats.setText(f"Antrean: {self.current_batch.valid_count}   Berhasil: 0   Gagal: 0")
                self.status_badge.setText("RUNNING")
                self.status_badge.setStyleSheet("background-color: #78350f; color: #fbbf24; padding: 4px 12px; border-radius: 4px; font-weight: bold; border: none;")
                self.status_text.setText("Mengunduh video, mohon tunggu...")
                self.btn_start.setEnabled(False)
                
                self.log("START", f"Memulai unduhan (Batch ID: {self.current_batch.id})...")
                
                self.worker = BatchWorker(self.current_batch.id)
                self.worker.finished_signal.connect(self.on_download_finished)
                self.worker.error_signal.connect(self.on_download_error)
                self.worker.start()
            else:
                self.log("ERROR", "Tidak ada link yang valid untuk diproses.")
                QMessageBox.warning(self, "Peringatan", "Tidak ada URL valid untuk didownload.")
                
        except Exception as e:
            self.log("ERROR", str(e))
            QMessageBox.critical(self, "Error", f"Gagal:\n{str(e)}")

    def on_download_finished(self, batch_id):
        self.btn_start.setEnabled(True)
        
        db = SessionLocal()
        batch = db.query(Batch).filter(Batch.id == batch_id).first()
        
        self.status_badge.setText("DONE")
        self.status_badge.setStyleSheet("background-color: #1e3a8a; color: #60a5fa; padding: 4px 12px; border-radius: 4px; font-weight: bold; border: none;")
        self.status_text.setText("Unduhan selesai diproses.")
        
        self.lbl_stats.setText(f"Antrean: 0   Berhasil: {batch.success_count}   Gagal: {batch.failed_count}")
        
        self.log("FINISH", f"Proses selesai! Sukses: {batch.success_count}, Gagal: {batch.failed_count}")
        if batch.zip_path:
            self.log("FINISH", f"File ZIP tersimpan di: {batch.zip_path}")
            
    def on_download_error(self, error_msg):
        self.btn_start.setEnabled(True)
        self.status_badge.setText("ERROR")
        self.status_badge.setStyleSheet("background-color: #7f1d1d; color: #f87171; padding: 4px 12px; border-radius: 4px; font-weight: bold; border: none;")
        self.status_text.setText("Terjadi kesalahan sistem.")
        self.log("ERROR", error_msg)
