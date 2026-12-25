import asyncio
from pathlib import Path
from datetime import datetime
from app.database.database import SessionLocal
from app.database.models import DownloadItem, Batch
from app.services.media_resolver import MediaResolver
from app.services.download_service import DownloadService
from app.services.transcription_service import TranscriptionService
from app.services.audio_extractor import AudioExtractor
from app.utils.validators import FileValidator
from app.config import settings
from app.utils.logger import logger

class QueueManager:
    def __init__(self, concurrent_downloads: int = settings.DEFAULT_CONCURRENT_DOWNLOADS, item_callback=None):
        self.concurrent_downloads = concurrent_downloads
        self.item_callback = item_callback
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

    def _notify_callback(self, item: DownloadItem, event_type: str = "update", extra_data: dict = None):
        if self.item_callback:
            try:
                data = {
                    "item_id": item.id,
                    "batch_id": item.batch_id,
                    "row_number": item.row_number,
                    "status": item.status,
                    "title": item.video_title or "",
                    "transcript": item.transcript_text or "",
                    "event_type": event_type,
                    "error_message": item.error_message or ""
                }
                if extra_data:
                    data.update(extra_data)
                self.item_callback(data)
            except Exception as e:
                logger.warning(f"Error in item_callback: {e}")
                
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
            db.close()
            return
            
        try:
            batch = db.query(Batch).filter(Batch.id == item.batch_id).first()
            download_mode = (batch.download_mode or "COMPLETE").upper() if batch else "COMPLETE"
            
            batch_temp_dir = settings.BATCHES_DIR / batch.batch_code / "temp"
            batch_completed_dir = settings.BATCHES_DIR / batch.batch_code / "completed"
            batch_temp_dir.mkdir(parents=True, exist_ok=True)
            batch_completed_dir.mkdir(parents=True, exist_ok=True)

            audio_filename = f"{item.row_number:04d}_audio.mp3"
            dest_audio = batch_completed_dir / audio_filename
            video_filename = f"{item.row_number:04d}_video.mp4"
            dest_video = batch_completed_dir / video_filename
            txt_filename = f"{item.row_number:04d}_transkrip.txt"
            dest_txt = batch_completed_dir / txt_filename

            has_valid_video = dest_video.exists() and FileValidator.is_valid_video(dest_video)
            has_valid_audio = dest_audio.exists() and FileValidator.is_valid_audio(dest_audio)
            temp_stt_source = batch_temp_dir / f"stt_source_{item.row_number:04d}.mp3"
            has_temp_stt = temp_stt_source.exists() and FileValidator.is_valid_audio(temp_stt_source)

            need_resolve = True
            if download_mode == "VIDEO" and has_valid_video:
                need_resolve = False
            elif download_mode == "AUDIO" and has_valid_audio:
                need_resolve = False
            elif download_mode == "COMPLETE" and has_valid_video and has_valid_audio:
                need_resolve = False
            elif download_mode == "SCRIPT" and has_temp_stt:
                need_resolve = False

            video_url = None
            music_url = None

            if need_resolve:
                item.status = "RESOLVING"
                item.error_message = None
                item.started_at = datetime.utcnow()
                db.commit()
                self._notify_callback(item, "resolving")
                
                # 1. Resolve Media URL (TikTok atau Shopee)
                resolved = await MediaResolver.resolve_full(item.source_url, platform=item.platform)
                item.platform = resolved.get("platform", item.platform or "TIKTOK")
                item.video_title = resolved.get("title", "") or item.video_title or ""
                video_url = resolved.get("video_url")
                music_url = resolved.get("music_url")
            
            item.status = "DOWNLOADING"
            db.commit()
            self._notify_callback(item, "downloading")
            
            final_video_path = None
            final_audio_path = None
            final_transcript_path = None
            transcript_text = None
            
            # 2. Download sesuai Mode

            # 2.1 Download Video (jika Mode VIDEO atau COMPLETE)
            if download_mode in ["VIDEO", "COMPLETE"]:
                if has_valid_video:
                    logger.info(f"Item {item.id}: Menggunakan file video lokal yang sudah terunduh ({dest_video.name})")
                    final_video_path = dest_video
                else:
                    if not video_url:
                        raise ValueError("URL video MP4 tidak ditemukan.")
                    temp_video = batch_temp_dir / video_filename
                    await DownloadService.download_file(video_url, temp_video)
                    
                    if not FileValidator.is_valid_video(temp_video):
                        raise ValueError("File video rusak atau tidak valid.")
                    
                    if dest_video.exists():
                        dest_video.unlink()
                    temp_video.rename(dest_video)
                    final_video_path = dest_video

                item.video_path = str(dest_video)
                item.final_path = str(dest_video)
                item.filename = video_filename
                
            # 2.2 Download atau Ekstrak Audio (jika Mode AUDIO atau COMPLETE)
            if download_mode in ["AUDIO", "COMPLETE"]:
                audio_downloaded = dest_audio.exists() and FileValidator.is_valid_audio(dest_audio)

                # Prioritas 1 (Mode COMPLETE): Jika file video sudah ada di lokal, ekstrak langsung audio MP3 dari video.
                # Ini jauh lebih cepat (0.4 detik lokal vs unduh ulang), bebas throttling CDN musik,
                # dan menjamin suara voiceover asli kreator di dalam video ikut terekstrak untuk transkrip copywriting.
                if not audio_downloaded and final_video_path and final_video_path.exists():
                    try:
                        logger.info(f"Item {item.id}: Mengekstrak audio MP3 langsung dari file video lokal...")
                        temp_extracted = batch_temp_dir / f"extracted_{audio_filename}"
                        await AudioExtractor.extract_audio(final_video_path, temp_extracted)
                        if FileValidator.is_valid_audio(temp_extracted):
                            if dest_audio.exists():
                                dest_audio.unlink()
                            temp_extracted.rename(dest_audio)
                            audio_downloaded = True
                    except Exception as ext_err:
                        logger.warning(f"Gagal ekstrak audio dari video lokal item {item.id}: {ext_err}, mencoba music_url...")

                # Prioritas 2: Unduh dari music_url (untuk Mode AUDIO pada TikTok, atau fallback jika ekstraksi gagal)
                if not audio_downloaded and music_url:
                    try:
                        temp_audio = batch_temp_dir / f"raw_{audio_filename}"
                        await DownloadService.download_file(music_url, temp_audio)
                        if FileValidator.is_valid_audio(temp_audio):
                            # Pastikan hasil akhir benar-benar MP3 (konversi jika CDN mengembalikan M4A/AAC)
                            try:
                                temp_converted = batch_temp_dir / f"conv_{audio_filename}"
                                await AudioExtractor.extract_audio(temp_audio, temp_converted)
                                temp_audio.unlink(missing_ok=True)
                                temp_audio = temp_converted
                            except Exception:
                                pass
                            if dest_audio.exists():
                                dest_audio.unlink()
                            temp_audio.rename(dest_audio)
                            audio_downloaded = True
                        else:
                            logger.warning(f"Audio dari music_url tidak valid untuk item {item.id}, fallback ke ekstraksi stream video.")
                    except Exception as audio_err:
                        logger.warning(f"Gagal unduh langsung audio item {item.id}: {audio_err}, fallback ke ekstraksi stream video.")

                # Prioritas 3: Jika di Mode AUDIO dan belum dapat audio (misal Shopee Video / CDN / music_url gagal),
                # unduh video sementara lalu ekstrak MP3-nya
                if not audio_downloaded and video_url:
                    logger.info(f"Item {item.id}: Mengunduh stream video sementara untuk mengekstrak audio MP3...")
                    temp_video_for_audio = batch_temp_dir / f"temp_{item.row_number:04d}_for_audio.mp4"
                    try:
                        await DownloadService.download_file(video_url, temp_video_for_audio)
                        temp_extracted = batch_temp_dir / f"extracted_{audio_filename}"
                        await AudioExtractor.extract_audio(temp_video_for_audio, temp_extracted)
                        if dest_audio.exists():
                            dest_audio.unlink()
                        temp_extracted.rename(dest_audio)
                        audio_downloaded = True
                    finally:
                        if temp_video_for_audio.exists():
                            temp_video_for_audio.unlink()

                if audio_downloaded and dest_audio.exists() and FileValidator.is_valid_audio(dest_audio):
                    final_audio_path = dest_audio
                    item.audio_path = str(dest_audio)
                    if download_mode == "AUDIO":
                        item.final_path = str(dest_audio)
                        item.filename = audio_filename
                else:
                    if download_mode == "AUDIO":
                        raise ValueError("Gagal mendapatkan maupun mengekstrak file audio untuk item ini.")

            # 2.3 Mode SCRIPT SAJA: Ambil audio ringan sementara tanpa menyimpan file video/audio permanen
            if download_mode == "SCRIPT" and not has_temp_stt:
                if video_url:
                    temp_vid_stt = batch_temp_dir / f"temp_{item.row_number:04d}_for_stt.mp4"
                    try:
                        logger.info(f"Item {item.id}: Mengambil stream audio sementara untuk transkripsi (tanpa menyimpan video)...")
                        await DownloadService.download_file(video_url, temp_vid_stt)
                        await AudioExtractor.extract_audio_for_stt(temp_vid_stt, temp_stt_source)
                        has_temp_stt = temp_stt_source.exists() and FileValidator.is_valid_audio(temp_stt_source)
                    except Exception as vid_stt_err:
                        logger.warning(f"Gagal ekstrak audio STT dari stream video item {item.id}: {vid_stt_err}")
                    finally:
                        if temp_vid_stt.exists():
                            temp_vid_stt.unlink(missing_ok=True)

                if not has_temp_stt and music_url:
                    temp_aud_stt = batch_temp_dir / f"temp_{item.row_number:04d}_raw_stt.mp3"
                    try:
                        await DownloadService.download_file(music_url, temp_aud_stt)
                        await AudioExtractor.extract_audio_for_stt(temp_aud_stt, temp_stt_source)
                        has_temp_stt = temp_stt_source.exists() and FileValidator.is_valid_audio(temp_stt_source)
                    finally:
                        if temp_aud_stt.exists():
                            temp_aud_stt.unlink(missing_ok=True)

                if not has_temp_stt:
                    raise ValueError("Gagal mengambil stream audio untuk membuat script transkrip.")

            # 3. Transkripsi jika Mode == COMPLETE atau SCRIPT
            if download_mode in ["COMPLETE", "SCRIPT"]:
                item.status = "TRANSCRIBING"
                db.commit()
                self._notify_callback(item, "transcribing")
                
                target_audio_for_stt = temp_stt_source if download_mode == "SCRIPT" else (final_audio_path or final_video_path)
                if target_audio_for_stt and target_audio_for_stt.exists():
                    try:
                        transcript_text = await TranscriptionService.transcribe_audio(target_audio_for_stt)
                        item.transcript_text = transcript_text
                        
                        # Simpan ke file .txt
                        with open(dest_txt, "w", encoding="utf-8") as f:
                            f.write(f"JUDUL : {item.video_title or 'Tanpa Judul'}\n")
                            f.write(f"SUMBER: {item.source_url}\n")
                            f.write(f"WAKTU : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                            f.write("=" * 60 + "\n\n")
                            f.write("HASIL TRANSKRIP:\n")
                            f.write(transcript_text + "\n")
                            
                        final_transcript_path = dest_txt
                        item.transcript_path = str(dest_txt)
                        if download_mode == "SCRIPT":
                            item.video_path = None
                            item.audio_path = None
                            item.final_path = str(dest_txt)
                            item.filename = txt_filename
                        logger.info(f"File transkrip disimpan: {dest_txt.name}")

                        # Hapus file temp STT setelah transkripsi sukses
                        if download_mode == "SCRIPT" and temp_stt_source.exists():
                            temp_stt_source.unlink(missing_ok=True)
                    except Exception as stt_err:
                        logger.error(f"Gagal transkrip untuk item {item.id}: {stt_err}")
                        err_lower = str(stt_err).lower()
                        if item.attempt_count + 1 < settings.DEFAULT_MAX_RETRY and (
                            "429" in err_lower or "timeout" in err_lower or "503" in err_lower or "kuota" in err_lower
                        ):
                            raise RuntimeError(f"Transkripsi tertunda ({stt_err})") from stt_err
                        if download_mode == "SCRIPT":
                            # Di mode SCRIPT saja, gagal transkrip berarti item gagal (bukan sukses tanpa hasil)
                            if temp_stt_source.exists():
                                temp_stt_source.unlink(missing_ok=True)
                            raise RuntimeError(f"Gagal membuat script transkrip: {stt_err}") from stt_err
                        item.error_message = f"Transkrip dilewati: {str(stt_err)}"
                else:
                    if download_mode == "SCRIPT":
                        raise ValueError("Audio untuk transkripsi script tidak ditemukan.")
                    logger.warning(f"Tidak ada media audio yang bisa ditranskrip untuk item {item.id}")

            # 4. Finalisasi item
            item.status = "SUCCESS"
            total_size = 0
            for p in [final_video_path, final_audio_path, final_transcript_path]:
                if p and Path(p).exists():
                    total_size += Path(p).stat().st_size
            item.file_size = total_size
            item.completed_at = datetime.utcnow()
            db.commit()
            self._notify_callback(item, "success")
            
        except Exception as e:
            err_msg = str(e).strip() or f"{type(e).__name__}"
            logger.error(f"Error processing item {item_id}: {err_msg}")
            item.attempt_count += 1
            if item.attempt_count >= settings.DEFAULT_MAX_RETRY:
                if temp_stt_source.exists():
                    temp_stt_source.unlink(missing_ok=True)
                item.status = "FAILED"
                item.error_message = err_msg
                item.completed_at = datetime.utcnow()
                db.commit()
                self._notify_callback(item, "failed")
            else:
                item.status = "RETRYING"
                item.error_message = f"Mencoba ulang ({item.attempt_count}/{settings.DEFAULT_MAX_RETRY}): {err_msg}"
                db.commit()
                self._notify_callback(item, "retrying")
                logger.warning(f"Retrying item {item_id}, attempt {item.attempt_count}")
                await self.add_task(item_id)
        finally:
            db.close()
