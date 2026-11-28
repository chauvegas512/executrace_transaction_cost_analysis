"""Cầu nối giữa DB và engine TCA (tca.py): đọc parent/fills/snapshots -> calculate_tca -> lưu tca_results.

Nguyên tắc (spec 3.8):
  * Thiếu decision/arrival/evaluation price -> KHÔNG tính (TCAUnavailable), không thay thế âm thầm.
  * Midpoint tại thời điểm khớp chỉ lấy từ snapshot tại hoặc TRƯỚC thời điểm đó, trong dung sai `tol_s`.
  * VWAP chỉ tính khi có total_volume/total_value luỹ kế ở hai đầu khoảng thực thi.
  * Mỗi chỉ số kèm `trace` = id của các bản ghi nguồn đã dùng.
"""
from __future__ import annotations

import json
import sqlite3
from bisect import bisect_right
from datetime import datetime, timedelta
from typing import Optional

from ..config import VN_TZ
from . import METHODOLOGY_VERSION
from .tca import Fill, calculate_tca

DEFAULT_TOL_S = 60


class TCAUnavailable(Exception):
    """Không đủ dữ liệu để tính TCA (vd. thiếu arrival price). `str(e)` là lý do."""


def _ts(s: str) -> datetime:
    """Parse ISO; nếu có offset thì đổi về giờ VN naive để so sánh không bị lỗi (checks.py sẽ cảnh báo định dạng)."""
    d = datetime.fromisoformat(s)
    return d if d.tzinfo is None else d.astimezone(VN_TZ).replace(tzinfo=None)


def two_sided(row) -> bool:
    b, a = row["bid_price_1"], row["ask_price_1"]
    return b is not None and a is not None and b > 0 and a >= b


class SnapshotIndex:
    """Tra cứu snapshot tại hoặc trước một thời điểm (không bao giờ nhìn sang tương lai)."""

    def __init__(self, rows):
        self.rows = list(rows)
        self.times = [_ts(r["timestamp"]) for r in self.rows]

    def at_or_before(self, ts: datetime, tol_s: int, need_quote: bool = False, need_volume: bool = False):
        i = bisect_right(self.times, ts) - 1
        while i >= 0:
            if ts - self.times[i] > timedelta(seconds=tol_s):
                return None
            r = self.rows[i]
            ok = (not need_quote or two_sided(r)) and \
                 (not need_volume or (r["total_volume"] is not None and r["total_value"] is not None))
            if ok:
                return r
            i -= 1
        return None


def _load(con: sqlite3.Connection, parent_order_id: str):
    con.row_factory = sqlite3.Row
    p = con.execute("SELECT * FROM parent_orders WHERE parent_order_id=?", (parent_order_id,)).fetchone()
    if p is None:
        raise TCAUnavailable(f"không có parent order {parent_order_id}")
    fills = con.execute(
        """SELECT f.* FROM execution_fills f JOIN child_orders c USING (child_order_id)
           WHERE c.parent_order_id=? ORDER BY f.execution_time, f.fill_id""", (parent_order_id,)).fetchall()
    snaps = con.execute("SELECT * FROM market_snapshots WHERE symbol=? ORDER BY timestamp",
                        (p["symbol"],)).fetchall()
    return p, fills, snaps


def compute_order_tca(con: sqlite3.Connection, parent_order_id: str, tol_s: int = DEFAULT_TOL_S) -> dict:
    p, fills, snaps = _load(con, parent_order_id)
    for key in ("decision_price", "arrival_price", "evaluation_price"):
        if p[key] is None:
            raise TCAUnavailable(f"thiếu {key} (không tự thay thế)")
    if p["arrival_time"] is None:
        raise TCAUnavailable("thiếu arrival_time (không tự thay thế)")

    idx = SnapshotIndex(snaps)
    notes: list[str] = []
    trace: dict = {"fills": [], "fill_midpoint_snapshots": {}, "arrival_snapshot": None,
                   "vwap_snapshots": None, "tolerance_seconds": tol_s}

    eng_fills = []
    for f in fills:
        fees = float(f["commission"] or 0) + float(f["tax"] or 0) + float(f["other_fees"] or 0)
        s = idx.at_or_before(_ts(f["execution_time"]), tol_s, need_quote=True)
        mid = (s["bid_price_1"] + s["ask_price_1"]) / 2 if s is not None else None
        eng_fills.append(Fill(f["execution_price"], int(f["execution_qty"]), fees, mid, f["execution_time"]))
        trace["fills"].append(f["fill_id"])
        trace["fill_midpoint_snapshots"][f["fill_id"]] = None if s is None else s["snapshot_id"]
    n_missing_mid = sum(1 for f in eng_fills if f.midpoint_at_fill is None)
    if n_missing_mid:
        notes.append(f"Data: {n_missing_mid}/{len(eng_fills)} fill không có snapshot hai chiều trong {tol_s}s trước đó.")

    arrival_ts = _ts(p["arrival_time"])
    sa = idx.at_or_before(arrival_ts, tol_s, need_quote=True)
    qb, qa = (sa["bid_price_1"], sa["ask_price_1"]) if sa is not None else (None, None)
    trace["arrival_snapshot"] = None if sa is None else sa["snapshot_id"]
    if sa is None:
        notes.append("Data: không có snapshot hai chiều tại arrival -> không tính quoted spread.")

    vwap = None
    if fills:
        s0 = idx.at_or_before(arrival_ts, tol_s, need_volume=True)
        s1 = idx.at_or_before(_ts(fills[-1]["execution_time"]), tol_s, need_volume=True)
        if s0 and s1 and s1["total_volume"] > s0["total_volume"] and _ts(s1["timestamp"]) > _ts(s0["timestamp"]):
            vwap = (s1["total_value"] - s0["total_value"]) / (s1["total_volume"] - s0["total_volume"])
            trace["vwap_snapshots"] = [s0["snapshot_id"], s1["snapshot_id"]]
        else:
            notes.append("Data: thiếu total_volume/total_value ở hai đầu khoảng thực thi -> không tính VWAP cost.")

    res = calculate_tca(side=p["side"], target_qty=int(p["target_qty"]), decision_price=p["decision_price"],
                        arrival_price=p["arrival_price"], evaluation_price=p["evaluation_price"],
                        fills=eng_fills, quoted_bid=qb, quoted_ask=qa, market_vwap=vwap)
    out = res.to_dict()
    out["warnings"] = list(out["warnings"]) + notes
    out["methodology_version"] = METHODOLOGY_VERSION
    out["trace"] = trace
    out["inputs"] = {"side": p["side"], "symbol": p["symbol"], "decision_price": p["decision_price"],
                     "arrival_price": p["arrival_price"], "evaluation_price": p["evaluation_price"],
                     "market_vwap": vwap, "quoted_bid": qb, "quoted_ask": qa}
    srcs: dict[str, int] = {}
    for f in fills:
        srcs[f["source"]] = srcs.get(f["source"], 0) + 1
    out["fill_sources"] = srcs
    return out


def save_result(con: sqlite3.Connection, parent_order_id: str, result: dict) -> None:
    con.execute("INSERT OR REPLACE INTO tca_results (parent_order_id, methodology_version, result_json, "
                "calculation_time) VALUES (?,?,?,?)",
                (parent_order_id, result["methodology_version"],
                 json.dumps(result, ensure_ascii=False, default=str),
                 datetime.now().isoformat(timespec="seconds")))
    con.commit()


def recalculate(con: sqlite3.Connection, parent_order_id: str, tol_s: int = DEFAULT_TOL_S) -> dict:
    """Tính + lưu. Ném TCAUnavailable nếu thiếu dữ liệu (khi đó kết quả cũ, nếu có, được giữ nguyên)."""
    result = compute_order_tca(con, parent_order_id, tol_s)
    save_result(con, parent_order_id, result)
    return result
