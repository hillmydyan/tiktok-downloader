import openpyxl
from typing import Dict, List, Tuple

class ExcelService:
    @staticmethod
    def parse_and_validate(file_path: str) -> Tuple[List[Dict], Dict[str, int]]:
        """
        Reads the Excel file, extracts URLs, and validates them.
        Returns a tuple of (list of items, summary stats).
        """
        workbook = openpyxl.load_workbook(file_path, read_only=True)
        sheet = workbook.active
        
        items = []
        summary = {
            "total": 0,
            "valid": 0,
            "duplicate": 0,
            "invalid": 0
        }
        
        header_row_values = []
        for row in sheet.iter_rows(min_row=1, max_row=1, values_only=True):
            header_row_values = row
            break
            
        if not header_row_values or "video_url" not in header_row_values:
            raise ValueError("Kolom 'video_url' tidak ditemukan di baris pertama.")
            
        url_col_index = header_row_values.index("video_url")
        seen_urls = set()
        
        for row_idx, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
            if url_col_index >= len(row):
                continue
                
            url = row[url_col_index]
            if not url:
                continue
                
            summary["total"] += 1
            url = str(url).strip()
            
            # Simple TikTok URL validation
            if "tiktok.com" not in url and "tiktokcdn.com" not in url:
                items.append({
                    "row_number": row_idx,
                    "source_url": url,
                    "normalized_url": url,
                    "status": "INVALID",
                    "error_message": "Not a TikTok URL"
                })
                summary["invalid"] += 1
                continue
                
            if url in seen_urls:
                items.append({
                    "row_number": row_idx,
                    "source_url": url,
                    "normalized_url": url,
                    "status": "DUPLICATE",
                    "error_message": "Duplicate URL"
                })
                summary["duplicate"] += 1
            else:
                seen_urls.add(url)
                items.append({
                    "row_number": row_idx,
                    "source_url": url,
                    "normalized_url": url,
                    "status": "READY",
                    "error_message": None
                })
                summary["valid"] += 1
                
        return items, summary
