import uuid
import asyncio
from datetime import datetime
from pathlib import Path
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

from app.database.database import SessionLocal
from app.database.models import Batch, DownloadItem
from app.services.excel_service import ExcelService
from app.core.queue_manager import QueueManager
from app.core.zip_manager import ZipManager
from app.config import settings
from app.utils.logger import logger

class BatchManager:
    def __init__(self, item_callback=None):
        self.item_callback = item_callback
        self.queue_manager = QueueManager(item_callback=item_callback)
        self._current_batch_id = None
        
    def create_batch_from_excel(self, file_path: str, download_mode: str = "VIDEO", platform: str = "TIKTOK") -> Batch:
        db = SessionLocal()
        items, summary = ExcelService.parse_and_validate(file_path, platform=platform)
        
        batch_code = f"batch_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        
        batch = Batch(
            batch_code=batch_code,
            source_filename=Path(file_path).name,
            total_count=summary["total"],
            valid_count=summary["valid"],
            duplicate_count=summary["duplicate"],
            invalid_count=summary["invalid"],
            platform=platform,
            download_mode=download_mode,
            status="READY"
        )
        db.add(batch)
        db.commit()
        db.refresh(batch)
        
        for data in items:
            item = DownloadItem(
                batch_id=batch.id,
                platform=data.get("platform", platform),
                row_number=data["row_number"],
                source_url=data["source_url"],
                normalized_url=data["normalized_url"],
                status=data["status"],
                error_message=data.get("error_message")
            )
            db.add(item)
            
        db.commit()
        db.close()
        return batch
        
    def create_batch_from_single_url(self, url: str, download_mode: str = "VIDEO", platform: str = "TIKTOK") -> Batch:
        db = SessionLocal()
        
        batch_code = f"batch_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        
        url = url.strip()
        status = "READY"
        error_message = None
        
        if platform == "TIKTOK":
            if "tiktok.com" not in url and "tiktokcdn.com" not in url:
                status = "INVALID"
                error_message = "Bukan URL TikTok yang valid"
        elif platform == "SHOPEE":
            if "shp.ee" not in url and "shopee.co" not in url and "susercontent.com" not in url:
                status = "INVALID"
                error_message = "Bukan URL Shopee Video yang valid"
        else:
            if not any(k in url for k in ["tiktok.com", "tiktokcdn.com", "shp.ee", "shopee.co"]):
                status = "INVALID"
                error_message = "Bukan URL TikTok atau Shopee yang valid"
            
        batch = Batch(
            batch_code=batch_code,
            source_filename="Single Link Input",
            total_count=1,
            valid_count=1 if status == "READY" else 0,
            duplicate_count=0,
            invalid_count=1 if status == "INVALID" else 0,
            platform=platform,
            download_mode=download_mode,
            status="READY"
        )
        db.add(batch)
        db.commit()
        db.refresh(batch)
        
        item = DownloadItem(
            batch_id=batch.id,
            platform=platform,
            row_number=1,
            source_url=url,
            normalized_url=url,
            status=status,
            error_message=error_message
        )
        db.add(item)
        db.commit()
        db.close()
        
        return batch
        
    async def start_batch(self, batch_id: int):
        self._current_batch_id = batch_id
        db = SessionLocal()
        batch = db.query(Batch).filter(Batch.id == batch_id).first()
        
        if not batch:
            logger.error(f"Batch {batch_id} not found.")
            db.close()
            return
            
        batch.status = "RUNNING"
        db.commit()
        
        valid_items = db.query(DownloadItem).filter(DownloadItem.batch_id == batch_id, DownloadItem.status == "READY").all()
        item_ids = [item.id for item in valid_items]
        db.close()
        
        await self.queue_manager.start()
        for item_id in item_ids:
            await self.queue_manager.add_task(item_id)
            
        await self.queue_manager.queue.join()
        await self.queue_manager.stop()
        
        self.finalize_batch(batch_id)
        
    def finalize_batch(self, batch_id: int):
        db = SessionLocal()
        batch = db.query(Batch).filter(Batch.id == batch_id).first()
        if not batch:
            db.close()
            return
        
        success_count = db.query(DownloadItem).filter(DownloadItem.batch_id == batch_id, DownloadItem.status == "SUCCESS").count()
        failed_count = db.query(DownloadItem).filter(DownloadItem.batch_id == batch_id, DownloadItem.status == "FAILED").count()
        
        batch.success_count = success_count
        batch.failed_count = failed_count
        batch.status = "GENERATING_ZIP"
        db.commit()
        
        completed_items = (
            db.query(DownloadItem)
            .filter(DownloadItem.batch_id == batch_id, DownloadItem.status == "SUCCESS")
            .order_by(DownloadItem.row_number.asc())
            .all()
        )
        
        # Kumpulkan semua file hasil (video, audio, transkrip)
        files_to_zip = set()
        for item in completed_items:
            for p in [item.video_path, item.audio_path, item.transcript_path, item.final_path]:
                if p and Path(p).exists():
                    files_to_zip.add(Path(p))
                    
        # Buat file Excel Rekap Transkrip jika mode COMPLETE atau SCRIPT (menggunakan fitur Script/Transkrip)
        batch_completed_dir = settings.BATCHES_DIR / batch.batch_code / "completed"
        batch_completed_dir.mkdir(parents=True, exist_ok=True)
        if (batch.download_mode or "").upper() in ["COMPLETE", "SCRIPT"]:
            summary_excel_path = self._generate_excel_summary(batch_completed_dir, completed_items, batch.download_mode)
            if summary_excel_path and summary_excel_path.exists():
                files_to_zip.add(summary_excel_path)
        
        prefix = "hasil_script" if (batch.download_mode or "").upper() == "SCRIPT" else "hasil_download"
        zip_name = f"{prefix}_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.zip"
        zip_path = settings.COMPLETED_DIR / zip_name
        
        if ZipManager.create_zip(zip_path, list(files_to_zip)):
            batch.zip_path = str(zip_path)
            batch.status = "COMPLETED" if failed_count == 0 else "COMPLETED_WITH_ERRORS"
        else:
            batch.status = "COMPLETED_WITH_ERRORS"
            
        batch.completed_at = datetime.utcnow()
        db.commit()
        logger.info(f"Batch {batch_id} finalized with status {batch.status}")
        db.close()

    def _generate_excel_summary(self, target_dir: Path, items, download_mode: str) -> Path:
        """
        Membuat file Excel rekapitulasi download dan transkrip untuk tim copywriting.
        """
        try:
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Rekap Download & Transkrip"
            
            is_script_only = (download_mode or "").upper() == "SCRIPT"
            if is_script_only:
                headers = ["No", "Platform", "URL Sumber", "Judul Video", "File Script", "Transkrip Teks"]
            else:
                headers = ["No", "Platform", "URL Sumber", "Judul Video", "File Video", "File Audio", "Transkrip Teks"]
            ws.append(headers)
            
            # Styling header
            header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
            header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
            thin_border = Border(
                left=Side(style='thin', color='CBD5E1'),
                right=Side(style='thin', color='CBD5E1'),
                top=Side(style='thin', color='CBD5E1'),
                bottom=Side(style='thin', color='CBD5E1')
            )
            
            for col_num in range(1, len(headers) + 1):
                cell = ws.cell(row=1, column=col_num)
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center", vertical="center")
                cell.border = thin_border
            
            for idx, item in enumerate(items, start=1):
                video_name = Path(item.video_path).name if item.video_path else "-"
                audio_name = Path(item.audio_path).name if item.audio_path else "-"
                script_name = Path(item.transcript_path).name if item.transcript_path else "-"
                transcript = item.transcript_text or "-"
                platform_label = getattr(item, "platform", "TIKTOK") or "TIKTOK"
                
                if is_script_only:
                    row_data = [
                        idx,
                        platform_label,
                        item.source_url,
                        item.video_title or "-",
                        script_name,
                        transcript
                    ]
                    wrap_cols = [4, 6]
                else:
                    row_data = [
                        idx,
                        platform_label,
                        item.source_url,
                        item.video_title or "-",
                        video_name,
                        audio_name,
                        transcript
                    ]
                    wrap_cols = [4, 7]
                ws.append(row_data)
                
                # Style row
                row_idx = idx + 1
                for col_num in range(1, len(row_data) + 1):
                    c = ws.cell(row=row_idx, column=col_num)
                    c.border = thin_border
                    c.alignment = Alignment(vertical="top", wrap_text=(col_num in wrap_cols))

            # Set column widths
            if is_script_only:
                col_widths = {1: 6, 2: 12, 3: 35, 4: 35, 5: 22, 6: 65}
            else:
                col_widths = {1: 6, 2: 12, 3: 35, 4: 35, 5: 20, 6: 20, 7: 60}
            for col_idx, width in col_widths.items():
                col_letter = openpyxl.utils.get_column_letter(col_idx)
                ws.column_dimensions[col_letter].width = width

            summary_file = target_dir / "rekap_transkrip.xlsx"
            wb.save(summary_file)
            logger.info(f"Excel rekap berhasil dibuat: {summary_file}")
            return summary_file
        except Exception as e:
            logger.error(f"Gagal membuat Excel rekap: {e}")
            return None
