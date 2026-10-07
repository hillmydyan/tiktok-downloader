import zipfile
from pathlib import Path
from typing import List
from app.utils.logger import logger

class ZipManager:
    @staticmethod
    def create_zip(zip_path: Path, files: List[Path], failed_report: Path = None) -> bool:
        """
        Creates a ZIP file containing all successful downloads and optionally a failed report.
        """
        logger.info(f"Creating ZIP file at {zip_path}")
        try:
            with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
                for file_path in files:
                    if file_path.exists():
                        zipf.write(file_path, arcname=file_path.name)
                        
                if failed_report and failed_report.exists():
                    zipf.write(failed_report, arcname=failed_report.name)
                    
            logger.info("ZIP creation completed successfully.")
            return True
        except Exception as e:
            logger.error(f"Failed to create ZIP: {e}")
            return False
