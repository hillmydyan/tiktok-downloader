from datetime import datetime
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Float
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()

class Batch(Base):
    __tablename__ = 'batches'

    id = Column(Integer, primary_key=True)
    batch_code = Column(String, unique=True, index=True)
    source_filename = Column(String)
    started_at = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime, nullable=True)
    total_count = Column(Integer, default=0)
    valid_count = Column(Integer, default=0)
    duplicate_count = Column(Integer, default=0)
    invalid_count = Column(Integer, default=0)
    success_count = Column(Integer, default=0)
    failed_count = Column(Integer, default=0)
    zip_path = Column(String, nullable=True)
    platform = Column(String, default="TIKTOK")
    download_mode = Column(String, default="COMPLETE")
    status = Column(String, default="IMPORTED")
    created_at = Column(DateTime, default=datetime.utcnow)

    items = relationship("DownloadItem", back_populates="batch", cascade="all, delete-orphan")


class DownloadItem(Base):
    __tablename__ = 'download_items'

    id = Column(Integer, primary_key=True)
    batch_id = Column(Integer, ForeignKey('batches.id'))
    platform = Column(String, default="TIKTOK")
    row_number = Column(Integer)
    source_url = Column(String)
    normalized_url = Column(String)
    status = Column(String, default="READY")
    filename = Column(String, nullable=True)
    video_title = Column(String, nullable=True)
    temp_path = Column(String, nullable=True)
    final_path = Column(String, nullable=True)
    video_path = Column(String, nullable=True)
    audio_path = Column(String, nullable=True)
    transcript_path = Column(String, nullable=True)
    transcript_text = Column(String, nullable=True)
    file_size = Column(Float, default=0)
    attempt_count = Column(Integer, default=0)
    error_message = Column(String, nullable=True)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    batch = relationship("Batch", back_populates="items")


class Setting(Base):
    __tablename__ = 'settings'

    key = Column(String, primary_key=True)
    value = Column(String)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
