"""Chụp arrival price / evaluation price từ snapshot NEO. Không bao giờ dùng snapshot tương lai
và không tự thay thế giá thiếu."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from .store import IngestStore


def _mid(row) -> Optional[float]:
    if row is None or row["bid_price_1"] is None or row["ask_price_1"] is None:
        return None
    return (row["bid_price_1"] + row["ask_price_1"]) / 2


def _snapshot_mid(store: IngestStore, symbol: str, ts: datetime, tol_s: int):
    row = store.last_snapshot_at_or_before(symbol, ts)
    if row is None:
        return None, "no_snapshot_before_time"
    if ts - datetime.fromisoformat(row["timestamp"]) > timedelta(seconds=tol_s):
        return None, "snapshot_older_than_tolerance"
    m = _mid(row)
    return (m, None) if m is not None else (None, "snapshot_has_no_two_sided_quote")


def capture_arrival(store: IngestStore, parent_order_id: str, tol_s: int = 60) -> dict:
    """arrival_time = giờ gửi child order đầu tiên (nếu chưa có); arrival_price = midpoint snapshot trước đó."""
    p = store.get_parent(parent_order_id)
    if p is None:
        raise KeyError(parent_order_id)
    at = p["arrival_time"]
    if at is None:
        r = store.con.execute("SELECT MIN(submit_time) FROM child_orders WHERE parent_order_id=?",
                              (parent_order_id,)).fetchone()
        if r[0] is None:
            return {"ok": False, "reason": "no_child_orders_yet"}
        at = r[0]
    ts = datetime.fromisoformat(at)
    mid, why = _snapshot_mid(store, p["symbol"], ts, tol_s)
    if mid is None:
        return {"ok": False, "reason": why, "arrival_time": at}
    store.update_parent(parent_order_id, arrival_price=mid, arrival_time=at)
    return {"ok": True, "arrival_price": mid, "arrival_time": at}


def capture_evaluation(store: IngestStore, parent_order_id: str, tol_s: int = 60,
                       now: Optional[datetime] = None) -> dict:
    """evaluation_price = midpoint snapshot tại hoặc trước evaluation_time. Chỉ chạy khi deadline đã qua."""
    p = store.get_parent(parent_order_id)
    if p is None:
        raise KeyError(parent_order_id)
    et = datetime.fromisoformat(p["evaluation_time"])
    if (now or datetime.now()) < et:
        return {"ok": False, "reason": "evaluation_deadline_not_reached"}
    mid, why = _snapshot_mid(store, p["symbol"], et, tol_s)
    if mid is None:
        return {"ok": False, "reason": why}
    store.update_parent(parent_order_id, evaluation_price=mid)
    return {"ok": True, "evaluation_price": mid}
