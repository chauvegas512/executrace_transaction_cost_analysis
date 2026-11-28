"""Kiểm định dữ liệu NEO THẬT (spec "Real-data validation"). Không có dữ liệu NEO -> trả về NO_DATA, không bịa kết quả."""
from __future__ import annotations

import csv
import json
import sqlite3
from collections import Counter

from ..neo.config import NEO_ORDER_MAP
from ..neo.normalizers import get_path, parse_time, to_float


def neo_status(con: sqlite3.Connection) -> dict:
    n = lambda sql: con.execute(sql).fetchone()[0]
    return {
        "neo_children": n("SELECT COUNT(*) FROM child_orders WHERE source='NEO'"),
        "neo_fills": n("SELECT COUNT(*) FROM execution_fills WHERE source='NEO'"),
        "neo_snapshots": n("SELECT COUNT(*) FROM market_snapshots WHERE source='NEO'"),
        "raw_events": n("SELECT COUNT(*) FROM neo_raw_events") if _has(con, "neo_raw_events") else 0,
        "pending_link": n("SELECT COUNT(*) FROM neo_raw_events WHERE status='PENDING_LINK'") if _has(con, "neo_raw_events") else 0,
    }


def _has(con, table) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _events(con):
    if not _has(con, "neo_raw_events"):
        return []
    out = []
    for r in con.execute("SELECT * FROM neo_raw_events WHERE stream='trading' ORDER BY event_id"):
        try:
            out.append((r["event_id"], r["status"], json.loads(r["payload_json"])))
        except ValueError:
            pass
    return out


def reconcile_stream_vs_fills(con: sqlite3.Connection) -> dict:
    """Với mỗi lệnh NEO: (qty − remainQty − cancelQty) ở sự kiện mới nhất phải bằng Σ fill đã lưu."""
    m = NEO_ORDER_MAP
    latest: dict[str, tuple] = {}
    for eid, _st, pl in _events(con):
        oid = get_path(pl, m["neo_order_id"])
        if oid is None:
            continue
        t = parse_time(get_path(pl, m["update_time"]))
        key = (t.isoformat() if t else "", eid)
        if str(oid) not in latest or key >= latest[str(oid)][0]:
            latest[str(oid)] = (key, pl)
    rows, bad = [], 0
    for oid, (_k, pl) in latest.items():
        qty, remain, cancel = (to_float(get_path(pl, m[k])) for k in ("order_qty", "remain_qty", "cancel_qty"))
        stored = con.execute("SELECT COALESCE(SUM(execution_qty),0) FROM execution_fills WHERE child_order_id=?",
                             (f"CO-{oid}",)).fetchone()[0]
        has_child = con.execute("SELECT 1 FROM child_orders WHERE child_order_id=?", (f"CO-{oid}",)).fetchone() is not None
        if qty is None or remain is None:
            rows.append({"neo_order_id": oid, "result": "SKIP", "note": "payload thiếu qty/remainQty"})
            continue
        expected = qty - remain - (cancel or 0)
        ok = has_child and abs(expected - stored) < 1e-6
        bad += 0 if ok else 1
        rows.append({"neo_order_id": oid, "expected_filled": expected, "stored_filled": stored,
                     "result": "OK" if ok else ("UNLINKED" if not has_child else "MISMATCH")})
    return {"orders": len(rows), "mismatches": bad, "rows": rows}


def event_integrity(con: sqlite3.Connection) -> dict:
    ev = _events(con)
    sids = [pl.get("_streamId") for _, _, pl in ev if pl.get("_streamId")]
    dup = [k for k, v in Counter(sids).items() if v > 1]
    seqs = [pl.get("_seq") for _, _, pl in ev if isinstance(pl.get("_seq"), int)]
    out_of_order = sum(1 for a, b in zip(seqs, seqs[1:]) if b < a)
    gaps = []
    if seqs:
        have = set(seqs)
        gaps = [s for s in range(min(seqs), max(seqs) + 1) if s not in have][:50]
    return {"events": len(ev), "duplicate_stream_ids": len(dup), "out_of_order_seq": out_of_order,
            "seq_gaps_sample": gaps, "note": "seq dùng chung mọi loại message nên khoảng trống có thể là message đã bị lọc (OTP, số dư...)"}


def reconcile_orderbook_csv(con: sqlite3.Connection, path: str) -> dict:
    """Đối chiếu với bản export /trading/orderBook. CSV cần cột: neo_order_id, filled_qty, avg_price
    (chấp nhận tên khác: orderId, execQty, execPrice). Cấu trúc payload orderBook thật chưa được xác nhận."""
    alias = {"neo_order_id": ("neo_order_id", "orderId"), "filled_qty": ("filled_qty", "execQty"),
             "avg_price": ("avg_price", "execPrice")}
    rows, bad = [], 0
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            g = lambda k: next((r[a] for a in alias[k] if a in r and r[a] != ""), None)
            oid, q, px = g("neo_order_id"), to_float(g("filled_qty")), to_float(g("avg_price"))
            if oid is None or q is None:
                rows.append({"neo_order_id": oid, "result": "SKIP", "note": "thiếu cột/giá trị"})
                continue
            d = con.execute("SELECT COALESCE(SUM(execution_qty),0) q, COALESCE(SUM(execution_qty*execution_price),0) v "
                            "FROM execution_fills WHERE child_order_id=?", (f"CO-{oid}",)).fetchone()
            avg = d["v"] / d["q"] if d["q"] else None
            ok = abs(d["q"] - q) < 1e-6 and (px is None or avg is None and q == 0 or (avg is not None and abs(avg - px) <= 1e-4 * px))
            bad += 0 if ok else 1
            rows.append({"neo_order_id": oid, "book_qty": q, "stored_qty": d["q"], "book_avg": px, "stored_avg": avg,
                         "result": "OK" if ok else "MISMATCH"})
    return {"orders": len(rows), "mismatches": bad, "rows": rows}


def run_real_validation(con: sqlite3.Connection, orderbook_csv: str | None = None) -> dict:
    con.row_factory = sqlite3.Row
    st = neo_status(con)
    if not (st["neo_fills"] or st["neo_children"] or st["neo_snapshots"] or st["raw_events"]):
        return {"status": "NO_DATA", "neo": st,
                "message": "Chưa có dữ liệu NEO thật trong DB -> các mục kiểm định dữ liệu thật CHƯA thực hiện được."}
    out = {"status": "OK", "neo": st, "stream_vs_fills": reconcile_stream_vs_fills(con),
           "event_integrity": event_integrity(con)}
    if orderbook_csv:
        out["orderbook"] = reconcile_orderbook_csv(con, orderbook_csv)
    # Trùng streamId trong log thô chỉ mang tính thông tin (fill đã được chống trùng khi ghi), không tính là lỗi.
    problems = out["stream_vs_fills"]["mismatches"] + out.get("orderbook", {}).get("mismatches", 0)
    out["status"] = "ISSUES" if problems else "OK"
    return out
