"""Cấu hình trung tâm: đường dẫn DB/báo cáo + nạp file .env (nếu có).

Mặc định mọi thứ nằm trong thư mục dự án, không cần đặt biến môi trường:
  DB       -> <dự án>/data/executrace.db      (đổi bằng biến EXECUTRACE_DB)
  Báo cáo  -> <dự án>/reports/
  NEO      -> <dự án>/.env  (NEO_USERNAME, NEO_PASSWORD)
"""
from __future__ import annotations

import os
from datetime import timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Việt Nam UTC+7, không có DST. Quy ước lưu trữ: ISO 8601 giờ Việt Nam, KHÔNG kèm offset.
VN_TZ = timezone(timedelta(hours=7), name="Asia/Ho_Chi_Minh")

try:  # python-dotenv là tuỳ chọn; không ghi đè biến môi trường đã đặt
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass


def get_db_path() -> str:
    return str(Path(os.environ.get("EXECUTRACE_DB") or ROOT / "data" / "executrace.db"))


def get_report_dir() -> Path:
    d = Path(os.environ.get("EXECUTRACE_REPORTS") or ROOT / "reports")
    d.mkdir(parents=True, exist_ok=True)
    return d
