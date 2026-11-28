"""Chuẩn hoá payload thô -> record nội bộ. Toàn bộ giả định về tên field nằm ở *_MAP.

CẢNH BÁO: các map mặc định là identity (tên field = tên nội bộ). Tên field thật của
stockInfo / Trading Stream CHƯA được xác minh; hãy capture payload thật rồi sửa map.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any, Optional

from .config import VN_TZ
from .models import FillPart, OrderEvent, RejectedEvent, SnapshotRecord

DEFAULT_STOCK_MAP = {k: k for k in (
    "symbol", "timestamp", "bid_price_1", "bid_volume_1", "ask_price_1", "ask_volume_1",
    "last_price", "total_volume", "total_value")}

DEFAULT_ORDER_MAP = {k: k for k in (
    "neo_order_id", "account_id", "symbol", "side", "order_type", "order_qty", "limit_price",
    "submit_time", "update_time", "status", "exec_id", "fill_time", "fill_price", "fill_qty",
    "commission", "tax", "other_fees", "remain_qty", "cancel_qty", "market")}

DEFAULT_SIDE_MAP = {"BUY": "BUY", "B": "BUY", "SELL": "SELL", "S": "SELL"}
DEFAULT_STATUS_MAP = {s: s for s in ("NEW", "PARTIALLY_FILLED", "FILLED", "CANCELLED", "REJECTED")}


def get_path(d: Any, path: Any) -> Any:
    """path: "a.b.c", hoặc danh sách đường dẫn (lấy giá trị khác None đầu tiên), hoặc None (tắt field)."""
    if path is None:
        return None
    if isinstance(path, (list, tuple)):
        for p in path:
            v = get_path(d, p)
            if v is not None:
                return v
        return None
    cur = d
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def to_float(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(str(v).replace(",", "")) if isinstance(v, str) else float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def parse_time(v: Any) -> Optional[datetime]:
    """Epoch (s hoặc ms), ISO có/không offset -> giờ VN naive.
    ISO không offset được coi là giờ VN (Asia/Ho_Chi_Minh)."""
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, datetime):
            ts = v
        elif isinstance(v, (int, float)):
            x = float(v)
            ts = datetime.fromtimestamp(x / 1000 if x > 1e11 else x, tz=VN_TZ)
        elif isinstance(v, str):
            ts = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
        else:
            return None
    except (ValueError, OverflowError, OSError):
        return None
    if ts.tzinfo is None:
        return ts
    return ts.astimezone(VN_TZ).replace(tzinfo=None)


def _hash(*parts: Any) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:20]


def normalize_snapshot(raw: dict, mapping: Optional[dict] = None, price_multiplier: float = 1.0,
                       received_at: Any = None, allow_receive_time: bool = False) -> SnapshotRecord:
    m = {**DEFAULT_STOCK_MAP, **(mapping or {})}
    g = lambda k: get_path(raw, m[k])
    symbol = g("symbol")
    if not isinstance(symbol, str) or not symbol.strip():
        raise RejectedEvent("missing_symbol")
    ts = parse_time(g("timestamp"))
    flags = []
    if ts is None:
        ts = parse_time(received_at) if allow_receive_time else None
        if ts is None:
            raise RejectedEvent("missing_or_invalid_timestamp")
        flags.append("timestamp_is_receive_time")

    def price(k):
        v = to_float(g(k))
        if v is None:
            return None
        if v <= 0:  # 0 thường nghĩa là "chưa có giá" (ATO/ATC/ngoài phiên): coi là thiếu, không phải giá
            flags.append(f"{k}_non_positive_treated_as_missing")
            return None
        return v * price_multiplier

    def qty(k):
        v = to_float(g(k))
        if v is not None and v < 0:
            flags.append(f"{k}_negative_treated_as_missing")
            return None
        return v

    bid, ask = price("bid_price_1"), price("ask_price_1")
    if bid is not None and ask is not None and bid > ask:
        flags.append("crossed_book")
    sym = symbol.strip().upper()
    last, tv, tval = price("last_price"), qty("total_volume"), qty("total_value")
    bv, av = qty("bid_volume_1"), qty("ask_volume_1")
    sid = _hash(sym, ts.isoformat(), bid, ask, last, tv, tval)
    return SnapshotRecord(sid, sym, ts, bid, bv, ask, av, last, tv, tval, tuple(flags))


def normalize_order_event(raw: dict, mapping: Optional[dict] = None, status_map: Optional[dict] = None,
                          side_map: Optional[dict] = None, price_multiplier: float = 1.0,
                          received_at: Any = None) -> OrderEvent:
    m = {**DEFAULT_ORDER_MAP, **(mapping or {})}
    sm = {**DEFAULT_STATUS_MAP, **(status_map or {})}
    sd = {**DEFAULT_SIDE_MAP, **(side_map or {})}
    g = lambda k: get_path(raw, m[k])

    oid = g("neo_order_id")
    if oid is None or str(oid).strip() == "":
        raise RejectedEvent("missing_neo_order_id")
    symbol = g("symbol")
    if not isinstance(symbol, str) or not symbol.strip():
        raise RejectedEvent("missing_symbol")
    side = sd.get(str(g("side")).strip().upper())
    if side is None:
        raise RejectedEvent("unknown_side")
    oq = to_float(g("order_qty"))
    if oq is None or oq <= 0:
        raise RejectedEvent("non_positive_order_qty")
    lp = to_float(g("limit_price"))
    if lp is not None and lp <= 0:
        lp = None  # lệnh thị trường/ATO/ATC thường có giá 0 hoặc chữ
    lp = lp * price_multiplier if lp is not None else None
    ut = parse_time(g("update_time")) or parse_time(received_at)
    if ut is None:
        raise RejectedEvent("missing_update_time")
    status = sm.get(str(g("status")).strip().upper(), str(g("status")).strip().upper())

    fill = None
    fq = to_float(g("fill_qty"))
    if fq not in (None, 0.0):
        fp = to_float(g("fill_price"))
        if fq < 0 or fp is None or fp <= 0:
            raise RejectedEvent("invalid_fill_price_or_qty")
        ft = parse_time(g("fill_time")) or ut
        eid = g("exec_id")
        fid = f"NEO-{eid}" if eid not in (None, "") else "NEOH-" + _hash(oid, ft.isoformat(), fp, fq)
        fill = FillPart(fid, ft, fp * price_multiplier, fq,
                        to_float(g("commission")), to_float(g("tax")), to_float(g("other_fees")))
    acct = g("account_id")
    return OrderEvent(str(oid), None if acct is None else str(acct), symbol.strip().upper(), side,
                      None if g("order_type") is None else str(g("order_type")), oq, lp,
                      parse_time(g("submit_time")), ut, status, fill,
                      to_float(g("remain_qty")), to_float(g("cancel_qty")))
