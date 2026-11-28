"""Lệnh NEO (Phase 3). Thường gọi qua:  run neo <lệnh>   (run.bat neo ...)

  check-login                                   kiểm tra đăng nhập (không in token)
  record   --symbols MWG,HPG [--out neo_raw.jsonl]   chỉ ghi payload thô ra file để xem (chưa vào DB)
  live     --symbols MWG,HPG [--auto-link]      nhận dữ liệu thật và ghi vào DB
  replay   --file neo_raw.jsonl                 nạp lại file đã ghi vào DB
  link     --neo-order-id X --parent-id PO-...  gắn lệnh NEO vào parent order
  finalize --parent-id PO-...                   chụp arrival/evaluation + tính TCA
Tài khoản/mật khẩu: file .env ở thư mục gốc dự án (NEO_USERNAME, NEO_PASSWORD)."""
from __future__ import annotations

import argparse
import asyncio

from ..analytics.service import TCAUnavailable, recalculate
from ..config import get_db_path
from ..data.database import connect
from .capture import capture_arrival, capture_evaluation
from .config import NeoCredentials, neo_ingest_config
from .ingest import Ingestor
from .sources import JsonlReplaySource, NeoWsSource, Recorder
from .store import IngestStore


async def consume(source, ingestor: Ingestor, report_every: int = 0) -> None:
    n = 0
    async for env in source.messages():
        ingestor.ingest(env)
        n += 1
        if report_every and n % report_every == 0:
            print(f"[{n}] {dict(ingestor.stats)}")


def _print_summary(ing: Ingestor) -> None:
    print("Kết quả:", dict(ing.stats))
    for f in ing.flags:
        print("CẢNH BÁO:", f)


def _run(coro, ing: Ingestor | None = None) -> None:
    try:
        asyncio.run(coro)
    except KeyboardInterrupt:
        print("\nĐã dừng.")
        if ing:
            _print_summary(ing)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="run neo", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-login")
    lv = sub.add_parser("live"); lv.add_argument("--symbols", required=True)
    lv.add_argument("--out"); lv.add_argument("--auto-link", action="store_true")
    r = sub.add_parser("record"); r.add_argument("--symbols", required=True); r.add_argument("--out", default="neo_raw.jsonl")
    p = sub.add_parser("replay"); p.add_argument("--file", required=True); p.add_argument("--auto-link", action="store_true")
    l = sub.add_parser("link"); l.add_argument("--neo-order-id", required=True); l.add_argument("--parent-id", required=True)
    f = sub.add_parser("finalize"); f.add_argument("--parent-id", required=True)
    a = ap.parse_args(argv)
    db = get_db_path()
    connect(db).close()                      # đảm bảo DB + schema tồn tại

    if a.cmd == "check-login":
        src = NeoWsSource(NeoCredentials.from_env(), [])
        asyncio.run(src._token())
        print("Đăng nhập NEO thành công (token hết hạn sau khoảng 3 giờ; không in token ra màn hình).")
    elif a.cmd == "record":
        src = Recorder(NeoWsSource(NeoCredentials.from_env(), a.symbols.split(",")), a.out)

        async def _drain():
            async for _ in src.messages():
                pass
        print(f"Đang ghi payload vào {a.out}. Nhấn Ctrl+C để dừng.")
        _run(_drain())
    elif a.cmd == "live":
        src = NeoWsSource(NeoCredentials.from_env(), a.symbols.split(","))
        if a.out:
            src = Recorder(src, a.out)
        ing = Ingestor(IngestStore(db), neo_ingest_config(auto_link=a.auto_link))
        print(f"Đang nhận dữ liệu NEO và ghi vào {db}. Nhấn Ctrl+C để dừng.")
        _run(consume(src, ing, report_every=50), ing)
    elif a.cmd == "replay":
        ing = Ingestor(IngestStore(db), neo_ingest_config(auto_link=a.auto_link))
        asyncio.run(consume(JsonlReplaySource(a.file), ing))
        _print_summary(ing)
    elif a.cmd == "link":
        store = IngestStore(db)
        store.link(a.neo_order_id, a.parent_id)
        n = Ingestor(store, neo_ingest_config()).reprocess_pending()
        print(f"Đã gắn. Xử lý lại {n} sự kiện đang chờ.")
    elif a.cmd == "finalize":
        store = IngestStore(db)
        print("arrival   :", capture_arrival(store, a.parent_id))
        print("evaluation:", capture_evaluation(store, a.parent_id))
        con = connect(db)
        try:
            res = recalculate(con, a.parent_id)
            print(f"TCA: IS = {res['implementation_shortfall']:,.0f} VND "
                  f"({res['implementation_shortfall_bps']:.2f} bps), fill rate {res['fill_rate_pct']:.1f}%")
            for w in res["warnings"]:
                print("  -", w)
        except TCAUnavailable as e:
            print(f"Chưa tính được TCA: {e}")
        finally:
            con.close()


if __name__ == "__main__":
    main()
