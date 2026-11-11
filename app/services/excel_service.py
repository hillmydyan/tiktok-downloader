import openpyxl
from typing import Dict, List, Tuple

class ExcelService:
    @staticmethod
    def parse_and_validate(file_path: str, platform: str = "TIKTOK") -> Tuple[List[Dict], Dict[str, int]]:
        """
        Reads the Excel file, extracts URLs, and validates them based on platform.
        platform can be 'TIKTOK', 'SHOPEE', or 'AUTO'.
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
            
            # Deteksi platform URL
            is_tiktok = ("tiktok.com" in url or "tiktokcdn.com" in url)
            is_shopee = ("shp.ee" in url or "shopee.co" in url or "susercontent.com" in url)
            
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
