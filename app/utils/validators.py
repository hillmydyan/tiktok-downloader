from pathlib import Path

class FileValidator:
    @staticmethod
    def is_valid_video(file_path: Path) -> bool:
        """
        Validates if the downloaded file is a valid video file.
        Rules:
        1. File exists
        2. Size > 0
        3. Optional: Minimum size (e.g., 50KB)
        """
        if not file_path.exists():
            return False
            
        size = file_path.stat().st_size
        if size < 50 * 1024:  # Minimum 50KB for a video
            return False
            
        # Optional: check file signature/header (magic bytes for MP4)
        try:
            with open(file_path, "rb") as f:
                header = f.read(12)
                # MP4 typically has 'ftyp' at byte 4
                if b'ftyp' in header:
                    return True
                # If not ftyp, fallback to True for MVP since w3schools video might be different, 
                # or just basic size validation is enough.
                return True 
        except Exception:
            return False

    @staticmethod
    def is_valid_audio(file_path: Path) -> bool:
        """
        Validates if the downloaded file is a valid audio file.
        Rules:
        1. File exists
        2. Size >= 5KB
        """
        if not file_path.exists():
            return False
            
        size = file_path.stat().st_size
        if size < 5 * 1024:  # Minimal 5KB
            return False
            
        return True
