import asyncio
from pathlib import Path
from app.database.database import SessionLocal
from app.database.models import DownloadItem, Batch
from app.services.video_resolver import VideoResolver
from app.services.download_service import DownloadService
from app.utils.validators import FileValidator
from app.config import settings
from app.utils.logger import logger
from datetime import datetime

class QueueManager:
    def __init__(self, concurrent_downloads: int = settings.DEFAULT_CONCURRENT_DOWNLOADS):
        self.concurrent_downloads = concurrent_downloads
        self.queue = asyncio.Queue()
        self.workers = []
        self._is_running = False
        
    async def start(self):
        self._is_running = True
        for i in range(self.concurrent_downloads):
            worker = asyncio.create_task(self._worker(f"Worker-{i+1}"))
            self.workers.append(worker)
            
    async def stop(self):
        self._is_running = False
        for worker in self.workers:
            worker.cancel()
        await asyncio.gather(*self.workers, return_exceptions=True)
        self.workers.clear()
        
    async def add_task(self, item_id: int):
        await self.queue.put(item_id)
        
    async def _worker(self, name: str):
        logger.info(f"{name} started.")
        while self._is_running:
            try:
                item_id = await self.queue.get()
                await self._process_item(item_id)
                self.queue.task_done()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"{name} encountered an error: {e}")
                
    async def _process_item(self, item_id: int):
        db = SessionLocal()
        item = db.query(DownloadItem).filter(DownloadItem.id == item_id).first()
        if not item:
            return
            
        try:
            item.status = "RESOLVING"
            item.started_at = datetime.utcnow()
            db.commit()
            
            video_url = await VideoResolver.resolve(item.source_url)
            
            item.status = "DOWNLOADING"
            db.commit()
            
            batch = db.query(Batch).filter(Batch.id == item.batch_id).first()
            batch_dir = settings.BATCHES_DIR / batch.batch_code / "temp"
            batch_dir.mkdir(parents=True, exist_ok=True)
            
            filename = f"{item.row_number:04d}_video.mp4"
            temp_path = batch_dir / filename
            
            await DownloadService.download_file(video_url, temp_path)
            
            item.status = "VERIFYING"
            item.temp_path = str(temp_path)
            item.filename = filename
            db.commit()
            
            if FileValidator.is_valid_video(temp_path):
                completed_dir = settings.BATCHES_DIR / batch.batch_code / "completed"
                completed_dir.mkdir(parents=True, exist_ok=True)
                final_path = completed_dir / filename
                
                # Replace if exists, or rename
                if final_path.exists():
                    final_path.unlink()
                temp_path.rename(final_path)
                
                item.final_path = str(final_path)
                item.status = "SUCCESS"
                item.file_size = final_path.stat().st_size
            else:
                item.status = "FAILED"
                item.error_message = "File validation failed or file is corrupted."
                
        except Exception as e:
            item.attempt_count += 1
            if item.attempt_count >= settings.DEFAULT_MAX_RETRY:
                item.status = "FAILED"
                item.error_message = str(e)
            else:
                item.status = "RETRYING"
                logger.warning(f"Retrying item {item_id}, attempt {item.attempt_count}")
                await self.add_task(item_id)
        finally:
            if item.status in ["SUCCESS", "FAILED"]:
                item.completed_at = datetime.utcnow()
            db.commit()
