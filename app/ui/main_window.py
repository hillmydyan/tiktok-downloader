import sys
import asyncio
from pathlib import Path
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, 
    QFileDialog, QMessageBox, QProgressBar, QLineEdit, QFrame, QGroupBox, QPlainTextEdit, 
    QGridLayout, QRadioButton, QButtonGroup, QDialog, QCheckBox, QStackedWidget, QComboBox
)
from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtGui import QFont, QIcon, QColor, QCursor

from app.services.excel_service import ExcelService
from app.services.settings_service import SettingsService
from app.services.transcription_service import TranscriptionService
from app.core.batch_manager import BatchManager
from app.database.database import SessionLocal, init_db
from app.database.models import Batch, DownloadItem
from app.config import settings
from app.ui.svg_icons import get_svg_icon, get_svg_pixmap

class ApiTestWorker(QThread):
    result_signal = Signal(bool, str, list)

    def __init__(self, key: str, provider: str = "AUTO", base_url: str = "", model: str = ""):
        super().__init__()
        self.key = key
        self.provider = provider
        self.base_url = base_url
        self.model = model

    def run(self):
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            ok, msg = loop.run_until_complete(
                TranscriptionService.test_api_key(
                    self.key,
                    provider=self.provider,
                    base_url=self.base_url,
                    model=self.model,
                )
            )
            models = []
            active = SettingsService.resolve_active_provider(api_key=self.key, provider=self.provider)
            if ok and active == "9ROUTER":
                ok_m, models, _ = loop.run_until_complete(
                    TranscriptionService.fetch_nine_router_models(self.key, base_url=self.base_url)
                )
                if not ok_m:
                    models = []
            self.result_signal.emit(ok, msg, models)
        except Exception as e:
            self.result_signal.emit(False, str(e), [])
        finally:
            loop.close()

class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Pengaturan API Transkripsi (9Router / Gemini)")
        self.resize(560, 480)
        self.setStyleSheet("""
            QDialog {
                background-color: #0f172a;
                color: #f8fafc;
            }
            QLabel {
                color: #e2e8f0;
                font-family: 'Segoe UI', sans-serif;
            }
            QLineEdit, QComboBox {
                background-color: #1e293b;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 9px 10px;
                color: #f8fafc;
                font-size: 13px;
            }
            QComboBox QAbstractItemView {
                background-color: #1e293b;
                color: #f8fafc;
                selection-background-color: #0284c7;
            }
            QPushButton {
                background-color: #334155;
                color: #f8fafc;
                border: none;
                border-radius: 6px;
                padding: 9px 16px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #475569;
            }
            QPushButton#primaryBtn {
                background-color: #0284c7;
            }
            QPushButton#primaryBtn:hover {
                background-color: #0369a1;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(25, 22, 25, 22)
        layout.setSpacing(10)

        title = QLabel("Konfigurasi API Transkripsi (9Router / Gemini)")
        title.setStyleSheet("font-size: 18px; font-weight: bold; color: #ffffff;")
        layout.addWidget(title)

        desc = QLabel(
            "Mendukung Gateway 9Router (key sk-...) maupun Google Gemini Direct (key AIzaSy...).\n"
            "Untuk 9Router lokal, jalankan 9router lalu arahkan Endpoint ke http://localhost:20128/v1 (atau IP server/LAN)."
        )
        desc.setStyleSheet("color: #94a3b8; font-size: 12px; line-height: 1.4;")
        desc.setWordWrap(True)
        layout.addWidget(desc)

        lbl_provider = QLabel("Provider API:")
        lbl_provider.setStyleSheet("font-weight: bold; font-size: 13px; margin-top: 4px;")
        layout.addWidget(lbl_provider)

        self.combo_provider = QComboBox()
        self.combo_provider.addItem("Auto (Deteksi Otomatis dari Key)", "AUTO")
        self.combo_provider.addItem("9Router / OpenAI-Compatible (sk-...)", "9ROUTER")
        self.combo_provider.addItem("Google Gemini Direct (AIzaSy...)", "GEMINI")
        saved_provider = SettingsService.get_api_provider()
        idx_prov = self.combo_provider.findData(saved_provider)
        if idx_prov >= 0:
            self.combo_provider.setCurrentIndex(idx_prov)
        self.combo_provider.currentIndexChanged.connect(self._update_field_visibility)
        layout.addWidget(self.combo_provider)

        lbl_key = QLabel("API Key:")
        lbl_key.setStyleSheet("font-weight: bold; font-size: 13px; margin-top: 4px;")
        layout.addWidget(lbl_key)

        self.input_key = QLineEdit()
        self.input_key.setPlaceholderText("Tempel key 9Router (sk-...) atau Gemini (AIzaSy...)")
        current_key = SettingsService.get_gemini_api_key()
        self.input_key.setText(current_key)
        self.input_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.input_key.textChanged.connect(self._update_field_visibility)
        layout.addWidget(self.input_key)

        self.chk_show = QCheckBox("Tampilkan API Key")
        self.chk_show.setStyleSheet("color: #94a3b8; font-size: 12px;")
        self.chk_show.toggled.connect(self.toggle_show_key)
        layout.addWidget(self.chk_show)

        # Bagian khusus 9Router (Endpoint URL & Model)
        self.router_group = QWidget()
        router_layout = QVBoxLayout(self.router_group)
        router_layout.setContentsMargins(0, 4, 0, 0)
        router_layout.setSpacing(6)

        lbl_url = QLabel("Base URL 9Router:")
        lbl_url.setStyleSheet("font-weight: bold; font-size: 13px;")
        router_layout.addWidget(lbl_url)

        self.input_base_url = QLineEdit()
        self.input_base_url.setPlaceholderText("http://localhost:20128/v1")
        self.input_base_url.setText(SettingsService.get_nine_router_base_url())
        router_layout.addWidget(self.input_base_url)

        lbl_model = QLabel("Model 9Router (Opsional — Kosongkan untuk Auto-Pilih):")
        lbl_model.setStyleSheet("font-weight: bold; font-size: 13px; margin-top: 4px;")
        router_layout.addWidget(lbl_model)

        self.combo_model = QComboBox()
        self.combo_model.setEditable(True)
        self.combo_model.lineEdit().setPlaceholderText("Auto (misal: gemini/gemini-2.5-flash atau whisper-1)")
        saved_model = SettingsService.get_nine_router_model()
        if saved_model:
            self.combo_model.addItem(saved_model)
            self.combo_model.setCurrentText(saved_model)
        else:
            self.combo_model.setEditText("")
        router_layout.addWidget(self.combo_model)

        layout.addWidget(self.router_group)

        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet("font-size: 12px; padding: 4px;")
        self.lbl_status.setWordWrap(True)
        layout.addWidget(self.lbl_status)

        layout.addStretch()

        # Action Buttons
        btn_layout = QHBoxLayout()
        self.btn_test = QPushButton("Test Koneksi")
        self.btn_test.setIcon(get_svg_icon("search", 14, "#ffffff"))
        self.btn_test.clicked.connect(self.test_connection)
        
        self.btn_save = QPushButton("Simpan")
        self.btn_save.setIcon(get_svg_icon("save", 14, "#ffffff"))
        self.btn_save.setObjectName("primaryBtn")
        self.btn_save.clicked.connect(self.save_key)

        btn_cancel = QPushButton("Tutup")
        btn_cancel.clicked.connect(self.reject)

        btn_layout.addWidget(self.btn_test)
        btn_layout.addStretch()
        btn_layout.addWidget(btn_cancel)
        btn_layout.addWidget(self.btn_save)
        layout.addLayout(btn_layout)

        self.test_worker = None
        self._update_field_visibility()

    def _update_field_visibility(self):
        provider = self.combo_provider.currentData()
        key = self.input_key.text().strip()
        resolved = SettingsService.resolve_active_provider(api_key=key, provider=provider)
        self.router_group.setVisible(resolved == "9ROUTER")

    def toggle_show_key(self, checked):
        if checked:
            self.input_key.setEchoMode(QLineEdit.EchoMode.Normal)
        else:
            self.input_key.setEchoMode(QLineEdit.EchoMode.Password)

    def test_connection(self):
        key = self.input_key.text().strip()
        if not key:
            self.lbl_status.setText("Masukkan API Key terlebih dahulu.")
            self.lbl_status.setStyleSheet("color: #f87171;")
            return

        provider = self.combo_provider.currentData()
        base_url = self.input_base_url.text().strip()
        model = self.combo_model.currentText().strip()
        resolved = SettingsService.resolve_active_provider(api_key=key, provider=provider)

        self.btn_test.setEnabled(False)
        target_name = "9Router" if resolved == "9ROUTER" else "Google Gemini"
        self.lbl_status.setText(f"Menguji koneksi ke {target_name}...")
        self.lbl_status.setStyleSheet("color: #fbbf24;")

        self.test_worker = ApiTestWorker(key, provider=provider, base_url=base_url, model=model)
        self.test_worker.result_signal.connect(self.on_test_result)
        self.test_worker.start()

    def on_test_result(self, ok: bool, msg: str, models: list):
        self.btn_test.setEnabled(True)
        if ok:
            self.lbl_status.setText(msg)
            self.lbl_status.setStyleSheet("color: #34d399; font-weight: bold;")
            if models:
                current_text = self.combo_model.currentText().strip()
                self.combo_model.clear()
                self.combo_model.addItem("")
                for m in models:
                    self.combo_model.addItem(m)
                self.combo_model.setEditText(current_text)
        else:
            self.lbl_status.setText(msg)
            self.lbl_status.setStyleSheet("color: #f87171; font-weight: bold;")

    def save_key(self):
        key = self.input_key.text().strip()
        provider = self.combo_provider.currentData()
        base_url = self.input_base_url.text().strip()
        model = self.combo_model.currentText().strip()

        SettingsService.set_gemini_api_key(key)
        SettingsService.set_api_provider(provider)
        SettingsService.set_nine_router_base_url(base_url)
        SettingsService.set_nine_router_model(model)
        SettingsService.set_setting("api_key_initialized", "1")
        QMessageBox.information(self, "Sukses", "Pengaturan API berhasil disimpan!")
        self.accept()

class BatchWorker(QThread):
    finished_signal = Signal(int)
    error_signal = Signal(str)
    item_signal = Signal(dict)

    def __init__(self, batch_id):
        super().__init__()
        self.batch_id = batch_id
        
    def _item_callback(self, data):
        self.item_signal.emit(data)

    def run(self):
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            
            manager = BatchManager(item_callback=self._item_callback)
            loop.run_until_complete(manager.start_batch(self.batch_id))
            
            self.finished_signal.emit(self.batch_id)
        except Exception as e:
            self.error_signal.emit(str(e))
        finally:
            loop.close()

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Kurma Video Downloader - TikTok & Shopee Video")
        self.resize(980, 820)
        
        # Inisialisasi migrasi database
        init_db()

        self.active_platform = "TIKTOK"
        self.current_batch = None
        self.worker = None
        self.excel_path = None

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
                margin-top: 10px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px;
                color: #94a3b8;
                font-weight: bold;
                font-size: 11px;
            }
            QLineEdit {
                background-color: #0f172a;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 8px;
                color: #f8fafc;
            }
            QPushButton {
                background-color: #334155;
                color: #f8fafc;
                border: none;
                border-radius: 6px;
                padding: 8px 16px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #475569;
            }
            QRadioButton {
                color: #f1f5f9;
                font-size: 13px;
                font-weight: 600;
                spacing: 8px;
            }
            QRadioButton::indicator {
                width: 18px;
                height: 18px;
                border-radius: 9px;
                border: 2px solid #64748b;
                background-color: #0f172a;
            }
            QRadioButton::indicator:checked {
                background-color: #0284c7;
                border: 2px solid #38bdf8;
            }
            QPlainTextEdit {
                background-color: #0B1120;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 10px;
                font-family: 'Consolas', monospace;
            }
        """)

        # Central Stacked Widget
        self.stacked_widget = QStackedWidget()
        self.setCentralWidget(self.stacked_widget)

        # Build Page 0: Home Platform Selection
        self.page_home = self._create_home_page()
        self.stacked_widget.addWidget(self.page_home)

        # Build Page 1: Workspace Downloader
        self.page_workspace = self._create_workspace_page()
        self.stacked_widget.addWidget(self.page_workspace)

        # Set default page to Home
        self.stacked_widget.setCurrentIndex(0)
        self.update_api_status()

    # =========================================================================
    # PAGE 0: HOME SELECTION SCREEN
    # =========================================================================
    def _create_home_page(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(40, 30, 40, 40)
        layout.setSpacing(25)

        # Top Header Home
        header_layout = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("KURMA VIDEO DOWNLOADER")
        title.setStyleSheet("font-size: 26px; font-weight: bold; color: #ffffff; letter-spacing: 1px;")
        subtitle = QLabel("Unduh Video No-Watermark, Ekstrak Audio MP3, & Transkrip Teks AI untuk Copywriting.")
        subtitle.setStyleSheet("color: #94a3b8; font-size: 13px;")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header_layout.addLayout(title_box)
        header_layout.addStretch()

        # Settings Box in Home
        settings_box = QFrame()
        settings_box.setStyleSheet("background-color: #1e293b; border-radius: 8px; border: 1px solid #334155; padding: 6px;")
        sb_layout = QHBoxLayout(settings_box)
        sb_layout.setContentsMargins(10, 5, 10, 5)
        self.home_api_badge = QLabel("API Gemini: ...")
        self.home_api_badge.setStyleSheet("font-size: 11px; font-weight: bold; border: none;")
        btn_settings = QPushButton("Pengaturan API")
        btn_settings.setIcon(get_svg_icon("settings", 14, "#94a3b8"))
        btn_settings.setStyleSheet("background-color: #0f172a; font-size: 11px; padding: 6px 12px; border: 1px solid #334155;")
        btn_settings.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_settings.clicked.connect(self.open_settings)
        sb_layout.addWidget(self.home_api_badge)
        sb_layout.addSpacing(10)
        sb_layout.addWidget(btn_settings)
        header_layout.addWidget(settings_box)

        layout.addLayout(header_layout)
        layout.addSpacing(20)

        # Center Call to Action
        cta_layout = QVBoxLayout()
        cta_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_pilih = QLabel("PILIH PLATFORM TARGET")
        lbl_pilih.setStyleSheet("font-size: 18px; font-weight: bold; color: #38bdf8; text-align: center;")
        lbl_pilih.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_desc = QLabel("Silakan pilih media yang ingin Anda proses hari ini:")
        lbl_desc.setStyleSheet("color: #94a3b8; font-size: 13px;")
        lbl_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cta_layout.addWidget(lbl_pilih)
        cta_layout.addWidget(lbl_desc)
        layout.addLayout(cta_layout)

        # Platform Cards Layout
        cards_layout = QHBoxLayout()
        cards_layout.setSpacing(30)
        cards_layout.setContentsMargins(20, 10, 20, 20)

        # Card 1: TikTok
        card_tiktok = QFrame()
        card_tiktok.setStyleSheet("""
            QFrame {
                background-color: #1e293b;
                border: 2px solid #0284c7;
                border-radius: 12px;
                padding: 20px;
            }
            QFrame:hover {
                background-color: #24344d;
                border: 2px solid #38bdf8;
            }
        """)
        tiktok_box = QVBoxLayout(card_tiktok)
        tiktok_box.setSpacing(15)
        
        icon_tiktok = QLabel()
        icon_tiktok.setPixmap(get_svg_pixmap("tiktok", 48, "#38bdf8"))
        icon_tiktok.setStyleSheet("border: none; padding: 4px;")
        icon_tiktok.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        lbl_tt_title = QLabel("TIKTOK DOWNLOADER")
        lbl_tt_title.setStyleSheet("font-size: 20px; font-weight: bold; color: #ffffff; border: none;")
        lbl_tt_title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lbl_tt_desc = QLabel(
            "• Unduh Video Bebas Watermark (.mp4)\n"
            "• Ekstrak Sound/Musik Audio (.mp3)\n"
            "• Transkrip AI Lengkap untuk Copywriting\n"
            "• Support Link tiktok.com & vt.tiktok.com"
        )
        lbl_tt_desc.setStyleSheet("color: #cbd5e1; font-size: 12px; line-height: 1.6; border: none;")
        
        btn_choose_tiktok = QPushButton("Buka TikTok Downloader")
        btn_choose_tiktok.setIcon(get_svg_icon("arrow_right", 16, "#ffffff"))
        btn_choose_tiktok.setStyleSheet("""
            QPushButton {
                background-color: #0284c7;
                color: #ffffff;
                font-size: 14px;
                padding: 12px;
                border-radius: 6px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #0369a1;
            }
        """)
        btn_choose_tiktok.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_choose_tiktok.clicked.connect(lambda: self.select_platform("TIKTOK"))

        tiktok_box.addWidget(icon_tiktok)
        tiktok_box.addWidget(lbl_tt_title)
        tiktok_box.addWidget(lbl_tt_desc)
        tiktok_box.addStretch()
        tiktok_box.addWidget(btn_choose_tiktok)
        cards_layout.addWidget(card_tiktok)

        # Card 2: Shopee Video
        card_shopee = QFrame()
        card_shopee.setStyleSheet("""
            QFrame {
                background-color: #1e293b;
                border: 2px solid #ea580c;
                border-radius: 12px;
                padding: 20px;
            }
            QFrame:hover {
                background-color: #3b2820;
                border: 2px solid #f97316;
            }
        """)
        shopee_box = QVBoxLayout(card_shopee)
        shopee_box.setSpacing(15)

        icon_shopee = QLabel()
        icon_shopee.setPixmap(get_svg_pixmap("shopee", 48, "#f97316"))
        icon_shopee.setStyleSheet("border: none; padding: 4px;")
        icon_shopee.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lbl_sp_title = QLabel("SHOPEE VIDEO DOWNLOADER")
        lbl_sp_title.setStyleSheet("font-size: 20px; font-weight: bold; color: #ffffff; border: none;")
        lbl_sp_title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lbl_sp_desc = QLabel(
            "• Unduh Video Asli Shopee (.mp4)\n"
            "• Ekstrak Audio / Voiceover (.mp3)\n"
            "• Transkrip AI Lengkap untuk Copywriting\n"
            "• Support Link id.shp.ee & sv.shopee.co.id"
        )
        lbl_sp_desc.setStyleSheet("color: #cbd5e1; font-size: 12px; line-height: 1.6; border: none;")

        btn_choose_shopee = QPushButton("Buka Shopee Downloader")
        btn_choose_shopee.setIcon(get_svg_icon("arrow_right", 16, "#ffffff"))
        btn_choose_shopee.setStyleSheet("""
            QPushButton {
                background-color: #ea580c;
                color: #ffffff;
                font-size: 14px;
                padding: 12px;
                border-radius: 6px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #c2410c;
            }
        """)
        btn_choose_shopee.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_choose_shopee.clicked.connect(lambda: self.select_platform("SHOPEE"))

        shopee_box.addWidget(icon_shopee)
        shopee_box.addWidget(lbl_sp_title)
        shopee_box.addWidget(lbl_sp_desc)
        shopee_box.addStretch()
        shopee_box.addWidget(btn_choose_shopee)
        cards_layout.addWidget(card_shopee)

        layout.addLayout(cards_layout)
        layout.addStretch()

        return widget

    # =========================================================================
    # PAGE 1: WORKSPACE DOWNLOADER
    # =========================================================================
    def _create_workspace_page(self) -> QWidget:
        widget = QWidget()
        main_layout = QVBoxLayout(widget)
        main_layout.setContentsMargins(25, 18, 25, 18)
        main_layout.setSpacing(12)

        # Header Section Workspace
        header_layout = QHBoxLayout()
        
        # Back Button
        btn_back = QPushButton("Ganti Platform")
        btn_back.setIcon(get_svg_icon("arrow_left", 14, "#f8fafc"))
        btn_back.setStyleSheet("""
            QPushButton {
                background-color: #1e293b;
                border: 1px solid #475569;
                color: #f8fafc;
                padding: 8px 14px;
                font-size: 12px;
                border-radius: 6px;
            }
            QPushButton:hover {
                background-color: #334155;
                border-color: #94a3b8;
            }
        """)
        btn_back.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_back.clicked.connect(self.go_to_home)
        header_layout.addWidget(btn_back)
        header_layout.addSpacing(15)

        # Workspace Title
        title_layout = QVBoxLayout()
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        self.ws_icon_label = QLabel()
        self.ws_icon_label.setStyleSheet("border: none;")
        self.ws_title = QLabel("KURMA DOWNLOADER")
        self.ws_title.setStyleSheet("font-size: 22px; font-weight: bold; color: #ffffff;")
        title_row.addWidget(self.ws_icon_label)
        title_row.addWidget(self.ws_title)
        title_row.addStretch()

        self.ws_subtitle = QLabel("Unduh video, ekstrak sound audio, & transkripsi otomatis.")
        self.ws_subtitle.setStyleSheet("color: #94a3b8; font-size: 11px;")
        title_layout.addLayout(title_row)
        title_layout.addWidget(self.ws_subtitle)
        header_layout.addLayout(title_layout)
        header_layout.addStretch()

        # Settings Box Workspace
        self.ws_settings_box = QFrame()
        self.ws_settings_box.setStyleSheet("background-color: #1e293b; border-radius: 8px; border: 1px solid #334155; padding: 6px;")
        sb_layout = QHBoxLayout(self.ws_settings_box)
        sb_layout.setContentsMargins(10, 5, 10, 5)
        self.api_badge = QLabel("Mode: Tanpa API")
        self.api_badge.setStyleSheet("font-size: 11px; font-weight: bold; border: none;")
        self.btn_open_settings = QPushButton("Pengaturan API")
        self.btn_open_settings.setIcon(get_svg_icon("settings", 14, "#94a3b8"))
        self.btn_open_settings.setStyleSheet("background-color: #0f172a; font-size: 11px; padding: 6px 12px; border: 1px solid #334155;")
        self.btn_open_settings.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_settings.clicked.connect(self.open_settings)
        sb_layout.addWidget(self.api_badge)
        sb_layout.addSpacing(10)
        sb_layout.addWidget(self.btn_open_settings)
        header_layout.addWidget(self.ws_settings_box)

        main_layout.addLayout(header_layout)

        # Mode Selection Group
        mode_group = QGroupBox("PILIHAN MODE DOWNLOAD")
        mode_layout = QGridLayout(mode_group)
        mode_layout.setContentsMargins(20, 16, 20, 12)
        mode_layout.setHorizontalSpacing(30)
        mode_layout.setVerticalSpacing(10)

        self.radio_video = QRadioButton("Video Saja (.mp4) — Tanpa API")
        self.radio_video.setIcon(get_svg_icon("video", 16, "#34d399"))
        self.radio_audio = QRadioButton("Sound Saja (.mp3) — Tanpa API")
        self.radio_audio.setIcon(get_svg_icon("music", 16, "#34d399"))
        self.radio_script = QRadioButton("Script Saja (Tanpa Simpan Video) — Wajib API")
        self.radio_script.setIcon(get_svg_icon("document", 16, "#38bdf8"))
        self.radio_complete = QRadioButton("Lengkap (Video + Sound + Script) — Wajib API")
        self.radio_complete.setIcon(get_svg_icon("document", 16, "#38bdf8"))

        saved_mode = SettingsService.get_download_mode()
        has_api_key = bool(SettingsService.get_gemini_api_key())
        if saved_mode == "AUDIO":
            self.radio_audio.setChecked(True)
        elif saved_mode == "SCRIPT" and has_api_key:
            self.radio_script.setChecked(True)
        elif saved_mode == "COMPLETE" and has_api_key:
            self.radio_complete.setChecked(True)
        else:
            self.radio_video.setChecked(True)

        self.radio_video.toggled.connect(self.on_mode_changed)
        self.radio_audio.toggled.connect(self.on_mode_changed)
        self.radio_script.toggled.connect(self.on_mode_changed)
        self.radio_complete.toggled.connect(self.on_mode_changed)

        mode_layout.addWidget(self.radio_video, 0, 0)
        mode_layout.addWidget(self.radio_audio, 0, 1)
        mode_layout.addWidget(self.radio_script, 1, 0)
        mode_layout.addWidget(self.radio_complete, 1, 1)
        mode_layout.setColumnStretch(2, 1)
        main_layout.addWidget(mode_group)

        # Input Section (Single Link & Excel)
        input_layout = QHBoxLayout()
        
        # Single Link
        self.single_group = QGroupBox("INPUT LINK")
        single_layout = QVBoxLayout(self.single_group)
        single_layout.setContentsMargins(15, 18, 15, 10)
        single_input_layout = QHBoxLayout()
        self.single_url_input = QLineEdit()
        self.single_url_input.setPlaceholderText("Masukkan link...")
        
        btn_paste = QPushButton("Paste")
        btn_paste.clicked.connect(self.paste_link)
        
        single_input_layout.addWidget(self.single_url_input)
        single_input_layout.addWidget(btn_paste)
        
        self.single_help = QLabel("Masukkan tautan yang valid lalu tekan Start Download.")
        self.single_help.setStyleSheet("color: #94a3b8; font-size: 11px;")
        
        single_layout.addLayout(single_input_layout)
        single_layout.addWidget(self.single_help)
        input_layout.addWidget(self.single_group)

        # Bulk Excel
        bulk_group = QGroupBox("IMPORT EXCEL")
        bulk_layout = QVBoxLayout(bulk_group)
        bulk_layout.setContentsMargins(15, 18, 15, 10)
        bulk_input_layout = QHBoxLayout()
        
        self.bulk_path_input = QLineEdit()
        self.bulk_path_input.setReadOnly(True)
        self.bulk_path_input.setPlaceholderText("Pilih file excel (.xlsx)...")
        
        btn_browse = QPushButton("Browse")
        btn_browse.clicked.connect(self.upload_excel)
        
        btn_clear = QPushButton("X")
        btn_clear.clicked.connect(self.clear_excel)
        btn_clear.setFixedWidth(36)
        
        bulk_input_layout.addWidget(self.bulk_path_input)
        bulk_input_layout.addWidget(btn_browse)
        bulk_input_layout.addWidget(btn_clear)
        
        bulk_help = QLabel("Kolom format Excel: kolom pertama 'video_url'.")
        bulk_help.setStyleSheet("color: #94a3b8; font-size: 11px;")
        
        bulk_layout.addLayout(bulk_input_layout)
        bulk_layout.addWidget(bulk_help)
        input_layout.addWidget(bulk_group)
        
        main_layout.addLayout(input_layout)

        # Start Button
        self.btn_start = QPushButton("START DOWNLOAD")
        self.btn_start.setObjectName("primaryButton")
        self.btn_start.setStyleSheet("""
            QPushButton#primaryButton {
                background-color: #0284c7;
                color: #ffffff;
                font-size: 15px;
                padding: 11px;
                border-radius: 6px;
                font-weight: bold;
            }
            QPushButton#primaryButton:hover {
                background-color: #0369a1;
            }
            QPushButton#primaryButton:disabled {
                background-color: #0f172a;
                color: #64748b;
                border: 1px solid #334155;
            }
        """)
        self.btn_start.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start.clicked.connect(self.start_download)
        main_layout.addWidget(self.btn_start)

        # Status row
        status_frame = QFrame()
        status_frame.setStyleSheet("background-color: #0B1120; border: 1px solid #334155; border-radius: 8px;")
        status_layout = QHBoxLayout(status_frame)
        status_layout.setContentsMargins(15, 8, 15, 8)
        
        status_title = QLabel("STATUS:")
        status_title.setStyleSheet("font-weight: bold; border: none; font-size: 12px;")
        self.status_badge = QLabel("READY")
        self.status_badge.setStyleSheet("background-color: #064e3b; color: #34d399; padding: 4px 12px; border-radius: 4px; font-weight: bold; border: none;")
        
        self.status_text = QLabel("Sistem siap. Pilih mode dan silakan input link / excel.")
        self.status_text.setStyleSheet("color: #94a3b8; border: none; font-size: 12px;")
        
        self.lbl_stats = QLabel("Antrean: 0   Berhasil: 0   Gagal: 0")
        self.lbl_stats.setStyleSheet("color: #94a3b8; font-weight: bold; border: none; font-size: 12px;")
        
        status_layout.addWidget(status_title)
        status_layout.addWidget(self.status_badge)
        status_layout.addSpacing(15)
        status_layout.addWidget(self.status_text)
        status_layout.addStretch()
        status_layout.addWidget(self.lbl_stats)
        
        main_layout.addWidget(status_frame)

        # Bottom 2-Column Split: Log (Left) and Transcript Preview (Right)
        bottom_layout = QHBoxLayout()
        bottom_layout.setSpacing(15)

        # Left Column: Log
        log_container = QVBoxLayout()
        log_header = QHBoxLayout()
        log_title = QLabel("LOG PROSES")
        log_title.setStyleSheet("font-weight: bold; color: #94a3b8; font-size: 11px;")
        btn_clear_log = QPushButton("Bersihkan")
        btn_clear_log.setStyleSheet("background: transparent; color: #0ea5e9; border: none; font-weight: normal; font-size: 11px;")
        btn_clear_log.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear_log.clicked.connect(lambda: self.log_text.clear())
        log_header.addWidget(log_title)
        log_header.addStretch()
        log_header.addWidget(btn_clear_log)
        log_container.addLayout(log_header)

        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet("color: #10b981; font-size: 11px;")
        log_container.addWidget(self.log_text)
        bottom_layout.addLayout(log_container, stretch=1)

        # Right Column: Transcript Preview (for Copywriters - only shown in COMPLETE mode)
        self.preview_widget = QWidget()
        preview_container = QVBoxLayout(self.preview_widget)
        preview_container.setContentsMargins(0, 0, 0, 0)
        preview_header = QHBoxLayout()
        self.preview_title = QLabel("PREVIEW SCRIPT / TRANSKRIP TERAKHIR")
        self.preview_title.setStyleSheet("font-weight: bold; color: #38bdf8; font-size: 11px;")
        
        self.btn_copy_transcript = QPushButton("Salin Teks")
        self.btn_copy_transcript.setIcon(get_svg_icon("copy", 14, "#ffffff"))
        self.btn_copy_transcript.setStyleSheet("background-color: #0284c7; color: #ffffff; padding: 4px 10px; font-size: 11px; border-radius: 4px;")
        self.btn_copy_transcript.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_transcript.clicked.connect(self.copy_transcript_to_clipboard)
        
        preview_header.addWidget(self.preview_title)
        preview_header.addStretch()
        preview_header.addWidget(self.btn_copy_transcript)
        preview_container.addLayout(preview_header)

        self.transcript_preview = QPlainTextEdit()
        self.transcript_preview.setReadOnly(True)
        self.transcript_preview.setPlaceholderText("Hasil script / transkrip copywriting akan muncul di sini secara otomatis...")
        self.transcript_preview.setStyleSheet("color: #f8fafc; font-size: 12px; line-height: 1.4;")
        preview_container.addWidget(self.transcript_preview)
        bottom_layout.addWidget(self.preview_widget, stretch=1)

        main_layout.addLayout(bottom_layout, stretch=1)

        return widget

    # =========================================================================
    # PLATFORM SWITCHING & LOGIC
    # =========================================================================
    def select_platform(self, platform: str):
        self.active_platform = platform
        self.clear_excel()
        self.single_url_input.clear()
        self.transcript_preview.clear()

        if platform == "TIKTOK":
            self.ws_icon_label.setPixmap(get_svg_pixmap("tiktok", 24, "#38bdf8"))
            self.ws_title.setText("KURMA TIKTOK DOWNLOADER")
            self.ws_title.setStyleSheet("font-size: 22px; font-weight: bold; color: #38bdf8;")
            self.ws_subtitle.setText("Unduh video TikTok tanpa watermark, audio musik MP3, & transkripsi copywriting.")
            self.single_group.setTitle("INPUT LINK TIKTOK")
            self.single_url_input.setPlaceholderText("https://www.tiktok.com/@username/video/...")
            self.single_help.setText("Masukkan link postingan TikTok (tiktok.com / vt.tiktok.com) lalu tekan Start Download.")
            self.btn_start.setStyleSheet("""
                QPushButton#primaryButton {
                    background-color: #0284c7;
                    color: #ffffff;
                    font-size: 15px;
                    padding: 11px;
                    border-radius: 6px;
                    font-weight: bold;
                }
                QPushButton#primaryButton:hover {
                    background-color: #0369a1;
                }
                QPushButton#primaryButton:disabled {
                    background-color: #0f172a;
                    color: #64748b;
                    border: 1px solid #334155;
                }
            """)
            self.preview_title.setStyleSheet("font-weight: bold; color: #38bdf8; font-size: 11px;")
            self.btn_copy_transcript.setStyleSheet("background-color: #0284c7; color: #ffffff; padding: 4px 10px; font-size: 11px; border-radius: 4px;")
            self.log("SISTEM", "Beralih ke mode TikTok Downloader.")

        elif platform == "SHOPEE":
            self.ws_icon_label.setPixmap(get_svg_pixmap("shopee", 24, "#f97316"))
            self.ws_title.setText("KURMA SHOPEE VIDEO DOWNLOADER")
            self.ws_title.setStyleSheet("font-size: 22px; font-weight: bold; color: #f97316;")
            self.ws_subtitle.setText("Unduh video Shopee asli, ekstrak audio voiceover, & transkripsi copywriting.")
            self.single_group.setTitle("INPUT LINK SHOPEE VIDEO")
            self.single_url_input.setPlaceholderText("https://id.shp.ee/... atau https://sv.shopee.co.id/share-video/...")
            self.single_help.setText("Masukkan link Shopee Video (id.shp.ee / sv.shopee.co.id) lalu tekan Start Download.")
            self.btn_start.setStyleSheet("""
                QPushButton#primaryButton {
                    background-color: #ea580c;
                    color: #ffffff;
                    font-size: 15px;
                    padding: 11px;
                    border-radius: 6px;
                    font-weight: bold;
                }
                QPushButton#primaryButton:hover {
                    background-color: #c2410c;
                }
                QPushButton#primaryButton:disabled {
                    background-color: #0f172a;
                    color: #64748b;
                    border: 1px solid #334155;
                }
            """)
            self.preview_title.setStyleSheet("font-weight: bold; color: #f97316; font-size: 11px;")
            self.btn_copy_transcript.setStyleSheet("background-color: #ea580c; color: #ffffff; padding: 4px 10px; font-size: 11px; border-radius: 4px;")
            self.log("SISTEM", "Beralih ke mode Shopee Video Downloader.")

        self.stacked_widget.setCurrentIndex(1)

    def go_to_home(self):
        self.stacked_widget.setCurrentIndex(0)

    def on_mode_changed(self):
        self.update_api_status()

    def update_api_status(self):
        key = SettingsService.get_gemini_api_key()
        active_provider = SettingsService.resolve_active_provider(api_key=key)
        provider_label = "9Router" if active_provider == "9ROUTER" else "Gemini"

        home_text = f"API {provider_label}: Aktif" if key else "API Transkrip: Opsional (Khusus Script)"
        home_color = "#34d399" if key else "#94a3b8"
        self.home_api_badge.setText(home_text)
        self.home_api_badge.setStyleSheet(f"color: {home_color}; font-weight: bold; font-size: 11px;")

        mode = self.get_selected_mode()
        if mode in ["VIDEO", "AUDIO"]:
            # Mode Video / Audio saja: Tidak butuh API sama sekali
            self.api_badge.setText("Mode Tanpa API (Langsung Download)")
            self.api_badge.setStyleSheet("color: #34d399; font-weight: bold; font-size: 11px;")
            self.btn_open_settings.setVisible(False)
            if hasattr(self, "preview_widget"):
                self.preview_widget.setVisible(False)
        else:
            # Mode SCRIPT / COMPLETE (dengan Script/Transkrip): Wajib menggunakan API Key
            self.btn_open_settings.setVisible(True)
            if hasattr(self, "preview_widget"):
                self.preview_widget.setVisible(True)
            if key:
                self.api_badge.setText(f"API {provider_label}: Aktif (Siap Transkrip)")
                self.api_badge.setStyleSheet("color: #34d399; font-weight: bold; font-size: 11px;")
            else:
                self.api_badge.setText("API Transkrip: Wajib Diisi!")
                self.api_badge.setStyleSheet("color: #f87171; font-weight: bold; font-size: 11px;")

    def open_settings(self):
        dlg = SettingsDialog(self)
        if dlg.exec():
            self.update_api_status()
            self.log("INFO", "Pengaturan API Key diperbarui.")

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
            self.log("INFO", f"Excel dimuat untuk {self.active_platform}: {file_name}")
            self.single_url_input.clear()

    def get_selected_mode(self) -> str:
        if self.radio_video.isChecked():
            return "VIDEO"
        elif self.radio_audio.isChecked():
            return "AUDIO"
        elif self.radio_script.isChecked():
            return "SCRIPT"
        else:
            return "COMPLETE"

    def copy_transcript_to_clipboard(self):
        text = self.transcript_preview.toPlainText().strip()
        if not text:
            QMessageBox.information(self, "Info", "Belum ada teks transkrip untuk disalin.")
            return
            
        clipboard = QApplication.clipboard()
        clipboard.setText(text)
        self.btn_copy_transcript.setText("Tersalin!")
        self.btn_copy_transcript.setIcon(get_svg_icon("check", 14, "#ffffff"))
        QTimer.singleShot(2000, self._reset_copy_transcript_button)

    def _reset_copy_transcript_button(self):
        self.btn_copy_transcript.setText("Salin Teks")
        self.btn_copy_transcript.setIcon(get_svg_icon("copy", 14, "#ffffff"))

    def start_download(self):
        mode = self.get_selected_mode()
        SettingsService.set_download_mode(mode)
        
        # Hanya wajib cek API Key jika user memilih mode dengan Script/Transkrip (COMPLETE atau SCRIPT).
        # Untuk mode VIDEO atau AUDIO, langsung jalan tanpa API sama sekali.
        if mode in ["COMPLETE", "SCRIPT"]:
            key = SettingsService.get_gemini_api_key()
            if not key:
                mode_label = "Script Saja (Tanpa Simpan Video)" if mode == "SCRIPT" else "Lengkap (Video + Sound + Script)"
                reply = QMessageBox.warning(
                    self, 
                    "Wajib API Key untuk Fitur Script / Transkrip", 
                    f"Anda memilih mode '{mode_label}'.\n"
                    "Fitur pembuatan script/transkrip wajib menggunakan API Key (9Router atau Gemini).\n\n"
                    "• Klik 'Yes' untuk memasukkan API Key sekarang.\n"
                    "• Klik 'No' jika batal (Anda bisa pilih mode 'Video Saja' atau 'Sound Saja' untuk download langsung tanpa API).",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                )
                if reply == QMessageBox.StandardButton.Yes:
                    self.open_settings()
                    if not SettingsService.get_gemini_api_key():
                        return
                else:
                    return

        url = self.single_url_input.text().strip()
        manager = BatchManager()
        
        try:
            if self.excel_path:
                self.log("PROCESS", f"Membuat antrean Excel [{self.active_platform}]: {Path(self.excel_path).name} (Mode: {mode})")
                self.current_batch = manager.create_batch_from_excel(
                    self.excel_path, 
                    download_mode=mode, 
                    platform=self.active_platform
                )
            elif url:
                self.log("PROCESS", f"Membuat antrean single link [{self.active_platform}]... (Mode: {mode})")
                self.current_batch = manager.create_batch_from_single_url(
                    url, 
                    download_mode=mode, 
                    platform=self.active_platform
                )
            else:
                QMessageBox.warning(self, "Peringatan", "Harap masukkan URL atau pilih file Excel.")
                return
                
            if self.current_batch.valid_count > 0:
                self.lbl_stats.setText(f"Antrean: {self.current_batch.valid_count}   Berhasil: 0   Gagal: 0")
                self.status_badge.setText("RUNNING")
                self.status_badge.setStyleSheet("background-color: #78350f; color: #fbbf24; padding: 4px 12px; border-radius: 4px; font-weight: bold; border: none;")
                self.status_text.setText("Sedang memproses, mohon tunggu...")
                self.btn_start.setEnabled(False)
                
                self.log("START", f"Memulai proses (Batch ID: {self.current_batch.id}, Platform: {self.active_platform}, Mode: {mode})...")
                
                self.worker = BatchWorker(self.current_batch.id)
                self.worker.item_signal.connect(self.on_item_event)
                self.worker.finished_signal.connect(self.on_download_finished)
                self.worker.error_signal.connect(self.on_download_error)
                self.worker.start()
            else:
                self.log("ERROR", f"Tidak ada link yang valid untuk platform {self.active_platform}.")
                QMessageBox.warning(self, "Peringatan", f"Tidak ada URL {self.active_platform} yang valid untuk didownload.")
                
        except Exception as e:
            self.log("ERROR", str(e))
            QMessageBox.critical(self, "Error", f"Gagal:\n{str(e)}")

    def on_item_event(self, data: dict):
        event_type = data.get("event_type")
        row = data.get("row_number", 1)
        title = data.get("title", "")
        short_title = (title[:40] + "...") if len(title) > 40 else title
        
        if event_type == "resolving":
            self.log("RESOLVE", f"Item #{row}: Mengambil link media & metadata...")
        elif event_type == "downloading":
            if self.get_selected_mode() == "SCRIPT":
                self.log("AUDIO-TEMP", f"Item #{row}: Mengambil audio sementara untuk transkripsi ({short_title})...")
            else:
                self.log("DOWNLOAD", f"Item #{row}: Mengunduh file media ({short_title})...")
        elif event_type == "transcribing":
            provider_label = "9Router" if SettingsService.resolve_active_provider() == "9ROUTER" else "Gemini"
            self.log("AI-STT", f"Item #{row}: Mengirim audio ke {provider_label} untuk transkripsi teks...")
            self.status_text.setText(f"Sedang mentranskrip audio item #{row} via {provider_label}...")
        elif event_type == "success":
            self.log("SUKSES", f"Item #{row} selesai diproses.")
            err_msg = data.get("error_message", "")
            if err_msg and "Transkrip" in err_msg:
                self.log("PERINGATAN", f"Item #{row}: {err_msg}")
                
            transcript = data.get("transcript", "")
            if transcript:
                preview_header = f"=== [{self.active_platform} Item #{row}] {title} ===\n\n"
                self.transcript_preview.setPlainText(preview_header + transcript)
            elif err_msg and "Transkrip" in err_msg:
                self.transcript_preview.setPlainText(f"[Item #{row}] Transkrip tidak tersedia:\n{err_msg}")
        elif event_type == "failed":
            err = data.get("error_message", "Gagal")
            self.log("GAGAL", f"Item #{row}: {err}")

    def on_download_finished(self, batch_id):
        self.btn_start.setEnabled(True)
        
        db = SessionLocal()
        batch = db.query(Batch).filter(Batch.id == batch_id).first()
        
        self.status_badge.setText("DONE")
        self.status_badge.setStyleSheet("background-color: #1e3a8a; color: #60a5fa; padding: 4px 12px; border-radius: 4px; font-weight: bold; border: none;")
        self.status_text.setText("Semua proses selesai.")
        
        self.lbl_stats.setText(f"Antrean: 0   Berhasil: {batch.success_count}   Gagal: {batch.failed_count}")
        self.log("FINISH", f"Proses selesai! Berhasil: {batch.success_count}, Gagal: {batch.failed_count}")
        if batch.zip_path:
            self.log("FINISH", f"File ZIP tersimpan di: {batch.zip_path}")
            
        db.close()
            
    def on_download_error(self, error_msg):
        self.btn_start.setEnabled(True)
        self.status_badge.setText("ERROR")
        self.status_badge.setStyleSheet("background-color: #7f1d1d; color: #f87171; padding: 4px 12px; border-radius: 4px; font-weight: bold; border: none;")
        self.status_text.setText("Terjadi kesalahan sistem.")
        self.log("ERROR", error_msg)
