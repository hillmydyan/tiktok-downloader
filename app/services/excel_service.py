import csv
from pathlib import Path
import openpyxl
from typing import Dict, List, Tuple

class ExcelService:
    VALID_HEADER_NAMES = {"video_url", "url", "link", "link_video", "tautan"}

    @classmethod
    def _extract_raw_rows(cls, file_path: str) -> List[Tuple]:
        path_obj = Path(file_path)
        if path_obj.suffix.lower() == ".csv":
            rows = []
            with open(path_obj, "r", encoding="utf-8-sig", errors="replace") as f:
                reader = csv.reader(f)
                for r in reader:
                    rows.append(tuple(r))
            return rows

        workbook = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        try:
            sheet = workbook.active
            return list(sheet.iter_rows(values_only=True))
        finally:
            workbook.close()

    @classmethod
    def parse_and_validate(cls, file_path: str, platform: str = "TIKTOK") -> Tuple[List[Dict], Dict[str, int]]:
        """
        Reads the Excel/CSV file, extracts URLs, and validates them based on platform.
        platform can be 'TIKTOK', 'SHOPEE', or 'AUTO'.
        Returns a tuple of (list of items, summary stats).
        """
        all_rows = cls._extract_raw_rows(file_path)
        
        items = []
        summary = {
            "total": 0,
            "valid": 0,
            "duplicate": 0,
            "invalid": 0
        }
        
        if not all_rows:
            raise ValueError("File Excel/CSV kosong.")

        header_row_values = all_rows[0]
        normalized_headers = [
            str(col).strip().lower() if col is not None else ""
            for col in header_row_values
        ]

        url_col_index = None
        start_row_idx = 2
        data_rows = all_rows[1:]

        # 1. Cek apakah ada header seperti 'video_url', 'url', 'link'
        for idx, h in enumerate(normalized_headers):
            if h in cls.VALID_HEADER_NAMES:
                url_col_index = idx
                break

        # 2. Jika tidak ada header standar, cek apakah baris pertama langsung berisi URL (http/https)
        if url_col_index is None:
            for idx, val in enumerate(header_row_values):
                if val is not None and str(val).strip().lower().startswith(("http://", "https://")):
                    url_col_index = idx
                    start_row_idx = 1
                    data_rows = all_rows
                    break

        if url_col_index is None:
            raise ValueError("Kolom 'video_url' tidak ditemukan di baris pertama.")
            
        seen_urls = set()
        
        for row_idx, row in enumerate(data_rows, start=start_row_idx):
            if not row or url_col_index >= len(row):
                continue
                
            url = row[url_col_index]
            if url is None or str(url).strip() == "":
                continue
                
            summary["total"] += 1
            url = str(url).strip()
            
            # Deteksi platform URL (case-insensitive)
            url_lower = url.lower()
            is_tiktok = ("tiktok.com" in url_lower or "tiktokcdn.com" in url_lower)
            is_shopee = ("shp.ee" in url_lower or "shopee.co" in url_lower or "susercontent.com" in url_lower)
            
            item_platform = "TIKTOK"
            if is_shopee:
                item_platform = "SHOPEE"
            elif is_tiktok:
                item_platform = "TIKTOK"
            else:
                item_platform = "UNKNOWN"

            # Validasi berdasarkan platform aktif
            is_valid = False
            error_msg = None
            
            if platform == "TIKTOK":
                if is_tiktok:
                    is_valid = True
                else:
                    error_msg = "Bukan URL TikTok yang valid"
            elif platform == "SHOPEE":
                if is_shopee:
                    is_valid = True
                else:
                    error_msg = "Bukan URL Shopee Video yang valid"
            else:  # AUTO / MIXED
                if is_tiktok or is_shopee:
                    is_valid = True
                else:
                    error_msg = "Bukan URL TikTok atau Shopee Video yang valid"
                    
            if not is_valid:
                items.append({
                    "row_number": row_idx,
                    "source_url": url,
                    "normalized_url": url,
                    "platform": item_platform,
                    "status": "INVALID",
                    "error_message": error_msg
                })
                summary["invalid"] += 1
                continue
                
            if url in seen_urls:
                items.append({
                    "row_number": row_idx,
                    "source_url": url,
                    "normalized_url": url,
                    "platform": item_platform,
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
                    "platform": item_platform,
                    "status": "READY",
                    "error_message": None
                })
                summary["valid"] += 1
                
        return items, summary
