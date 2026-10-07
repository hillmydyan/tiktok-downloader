import uuid
import asyncio
from datetime import datetime
from pathlib import Path

from app.database.database import SessionLocal
from app.database.models import Batch, DownloadItem
from app.services.excel_service import ExcelService
from app.core.queue_manager import QueueManager
from app.core.zip_manager import ZipManager
from app.config import settings
from app.utils.logger import logger

class BatchManager:
    def __init__(self):
        self.queue_manager = QueueManager()
        self._current_batch_id = None
        
    def create_batch_from_excel(self, file_path: str) -> Batch:
        db = SessionLocal()
        items, summary = ExcelService.parse_and_validate(file_path)
        
        batch_code = f"batch_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        
        batch = Batch(
            batch_code=batch_code,
            source_filename=Path(file_path).name,
            total_count=summary["total"],
            valid_count=summary["valid"],
            duplicate_count=summary["duplicate"],
            invalid_count=summary["invalid"],
            status="READY"
        )
        db.add(batch)
        db.commit()
        db.refresh(batch)
        
        for data in items:
            item = DownloadItem(
                batch_id=batch.id,
                row_number=data["row_number"],
                source_url=data["source_url"],
                normalized_url=data["normalized_url"],
                status=data["status"],
                error_message=data.get("error_message")
            )
            db.add(item)
            
        db.commit()
        return batch
        
    def create_batch_from_single_url(self, url: str) -> Batch:
        db = SessionLocal()
        
        batch_code = f"batch_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        
        url = url.strip()
        status = "READY"
        error_message = None
        if "tiktok.com" not in url and "tiktokcdn.com" not in url:
            status = "INVALID"
            error_message = "Bukan URL TikTok"
            
        batch = Batch(
            batch_code=batch_code,
            source_filename="Single Link Input",
            total_count=1,
            valid_count=1 if status == "READY" else 0,
            duplicate_count=0,
            invalid_count=1 if status == "INVALID" else 0,
            status="READY"
        )
        db.add(batch)
        db.commit()
        db.refresh(batch)
        
        item = DownloadItem(
            batch_id=batch.id,
            row_number=1,
            source_url=url,
            normalized_url=url,
            status=status,
            error_message=error_message
        )
        db.add(item)
        db.commit()
        
        return batch
        
    async def start_batch(self, batch_id: int):
        self._current_batch_id = batch_id
        db = SessionLocal()
        batch = db.query(Batch).filter(Batch.id == batch_id).first()
        
        if not batch:
            logger.error(f"Batch {batch_id} not found.")
            return
            
        batch.status = "RUNNING"
        db.commit()
        
        valid_items = db.query(DownloadItem).filter(DownloadItem.batch_id == batch_id, DownloadItem.status == "READY").all()
        
        await self.queue_manager.start()
        for item in valid_items:
            await self.queue_manager.add_task(item.id)
            
        await self.queue_manager.queue.join()
        await self.queue_manager.stop()
        
        self.finalize_batch(batch_id)
        
    def finalize_batch(self, batch_id: int):
        db = SessionLocal()
        batch = db.query(Batch).filter(Batch.id == batch_id).first()
        
        success_count = db.query(DownloadItem).filter(DownloadItem.batch_id == batch_id, DownloadItem.status == "SUCCESS").count()
        failed_count = db.query(DownloadItem).filter(DownloadItem.batch_id == batch_id, DownloadItem.status == "FAILED").count()
        
        batch.success_count = success_count
        batch.failed_count = failed_count
        batch.status = "GENERATING_ZIP"
        db.commit()
        
        completed_items = db.query(DownloadItem).filter(DownloadItem.batch_id == batch_id, DownloadItem.status == "SUCCESS").all()
        files_to_zip = [Path(item.final_path) for item in completed_items if item.final_path]
        
        zip_name = f"hasil_download_{datetime.now().strftime('%Y-%m-%d_%H-%M')}.zip"
        zip_path = settings.COMPLETED_DIR / zip_name
        
        if ZipManager.create_zip(zip_path, files_to_zip):
            batch.zip_path = str(zip_path)
            batch.status = "COMPLETED" if failed_count == 0 else "COMPLETED_WITH_ERRORS"
        else:
            batch.status = "COMPLETED_WITH_ERRORS"
            
        batch.completed_at = datetime.utcnow()
        db.commit()
        logger.info(f"Batch {batch_id} finalized with status {batch.status}")
