"""Kiểm tra chất lượng dữ liệu (spec 3.8) trên toàn bộ DB, áp dụng cho cả dữ liệu mô phỏng lẫn NEO thật."""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Optional

from ..analytics.service import SnapshotIndex
from ..config import VN_TZ

ERROR, WARN = "ERROR", "WARN"
_TZ = re.compile(r"T.*(Z|[+-]\d\d:?\d\d)$")


@dataclass
class Issue:
    severity: str
    code: str
    parent_order_id: Optional[str]
    detail: str

    def to_dict(self):
        return asdict(self)


def _ts(s: str) -> datetime:
    """Parse ISO; nếu có offset thì đổi về giờ VN naive để so sánh không bị lỗi (checks.py sẽ cảnh báo định dạng)."""
    d = datetime.fromisoformat(s)
    return d if d.tzinfo is None else d.astimezone(VN_TZ).replace(tzinfo=None)


def run_checks(con: sqlite3.Connection, tol_s: int = 60) -> dict:
    con.row_factory = sqlite3.Row
    issues: list[Issue] = []
    add = lambda sev, code, pid, detail: issues.append(Issue(sev, code, pid, detail))

    # ---- thống kê nguồn dữ liệu
    prov = {}
    for tbl in ("parent_orders", "child_orders", "execution_fills", "market_snapshots"):
        prov[tbl] = {r["source"]: r["n"] for r in con.execute(f"SELECT source, COUNT(*) n FROM {tbl} GROUP BY source")}

    # ---- định dạng thời gian (một quy ước duy nhất: giờ VN, ISO, không offset)
    for tbl, col in (("parent_orders", "decision_time"), ("parent_orders", "arrival_time"),
                     ("parent_orders", "evaluation_time"), ("child_orders", "submit_time"),
                     ("child_orders", "last_update_time"), ("execution_fills", "execution_time"),
                     ("market_snapshots", "timestamp")):
        bad = [r[0] for r in con.execute(f"SELECT {col} FROM {tbl} WHERE {col} IS NOT NULL")
               if not isinstance(r[0], str) or _TZ.search(r[0])]
        if bad:
            add(ERROR, "C08_timestamp_format", None, f"{tbl}.{col}: {len(bad)} giá trị có offset/không phải ISO (vd {bad[0]!r})")

    crossed = con.execute("SELECT COUNT(*) FROM market_snapshots WHERE bid_price_1>ask_price_1").fetchone()[0]
    if crossed:
        add(WARN, "C12_crossed_book", None, f"{crossed} snapshot có bid > ask")

    fills_total = fills_missing_mid = 0
    miss_by_source: dict[str, list[int]] = {}
    snap_cache: dict[str, SnapshotIndex] = {}

    for p in con.execute("SELECT * FROM parent_orders ORDER BY parent_order_id").fetchall():
        pid = p["parent_order_id"]
        children = con.execute("SELECT * FROM child_orders WHERE parent_order_id=?", (pid,)).fetchall()
        fills = con.execute("""SELECT f.*, c.submit_time, c.limit_price, c.order_type, c.order_qty AS child_qty,
                                      c.source AS child_source
                               FROM execution_fills f JOIN child_orders c USING (child_order_id)
                               WHERE c.parent_order_id=? ORDER BY f.execution_time""", (pid,)).fetchall()

        # C01 giá/KL/phí
        badf = [f["fill_id"] for f in fills if f["execution_price"] <= 0 or f["execution_qty"] <= 0
                or (f["commission"] or 0) < 0 or (f["tax"] or 0) < 0 or (f["other_fees"] or 0) < 0]
        if badf:
            add(ERROR, "C01_nonpositive_fill", pid, f"{len(badf)} fill giá/KL không dương hoặc phí âm: {badf[:3]}")
        # C02 vượt target
        tot = sum(f["execution_qty"] for f in fills)
        if tot > p["target_qty"]:
            add(ERROR, "C02_fills_exceed_target", pid, f"Σ khớp {tot:,} > target {p['target_qty']:,}")
        # C03 thiếu benchmark
        if fills or children:
            miss = [k for k in ("arrival_price", "arrival_time", "evaluation_price") if p[k] is None]
            if miss:
                add(WARN, "C03_missing_benchmark", pid, f"thiếu {', '.join(miss)} -> không tính được TCA (không tự thay thế)")
        # C14 trình tự thời gian benchmark
        try:
            if p["arrival_time"] and _ts(p["arrival_time"]) < _ts(p["decision_time"]):
                add(ERROR, "C14_arrival_before_decision", pid, "arrival_time trước decision_time")
            if p["arrival_time"] and p["evaluation_time"] and _ts(p["evaluation_time"]) < _ts(p["arrival_time"]):
                add(ERROR, "C14_evaluation_before_arrival", pid, "evaluation_time trước arrival_time")
        except ValueError:
            pass
        # C04/C05/C06/C07 sự kiện khớp
        seen = set()
        for f in fills:
            key = (f["child_order_id"], f["execution_time"], f["execution_price"], f["execution_qty"])
            if key in seen:
                add(WARN, "C07_duplicate_fill", pid, f"fill trùng nội dung: {f['fill_id']}")
            seen.add(key)
            if f["submit_time"] and f["execution_time"] < f["submit_time"] and _ts(f["execution_time"]) < _ts(f["submit_time"]):
                add(ERROR, "C04_fill_before_submit", pid, f"{f['fill_id']} khớp trước khi child được gửi")
            if p["evaluation_time"] and _ts(f["execution_time"]) > _ts(p["evaluation_time"]):
                add(WARN, "C05_fill_after_deadline", pid, f"{f['fill_id']} khớp sau evaluation_time")
            lp = f["limit_price"]
            if lp and (f["order_type"] in (None, "LO")) and (
                    (p["side"] == "BUY" and f["execution_price"] > lp) or (p["side"] == "SELL" and f["execution_price"] < lp)):
                add(ERROR, "C06_limit_violation", pid, f"{f['fill_id']} khớp {f['execution_price']} vượt giá giới hạn {lp}")
        # C10/C11 child
        for c in children:
            cf = [f for f in fills if f["child_order_id"] == c["child_order_id"]]
            q = sum(f["execution_qty"] for f in cf)
            if q > c["order_qty"]:
                add(ERROR, "C10_child_overfill", pid, f"{c['child_order_id']}: khớp {q:,} > đặt {c['order_qty']:,}")
            if c["order_status"] == "FILLED" and q < c["order_qty"]:
                add(WARN, "C10_filled_but_short", pid, f"{c['child_order_id']}: trạng thái FILLED nhưng khớp {q:,}/{c['order_qty']:,}")
            if cf and c["last_update_time"] and _ts(c["last_update_time"]) < _ts(max(f["execution_time"] for f in cf)):
                add(WARN, "C11_out_of_order_update", pid, f"{c['child_order_id']}: last_update_time sớm hơn fill cuối (sự kiện trễ/sai thứ tự)")
        # C09 lẫn nguồn
        srcs = {f["source"] for f in fills} | {c["source"] for c in children}
        if p["source"] == "SIMULATED" and "NEO" in srcs:
            add(ERROR, "C09_provenance_mix", pid, "parent SIMULATED nhưng chứa bản ghi NEO")
        if p["source"] != "SIMULATED" and "SIMULATED" in srcs:
            add(ERROR, "C09_provenance_mix", pid, f"parent {p['source']} nhưng chứa bản ghi SIMULATED")
        # C13 snapshot quanh fill
        if fills:
            idx = snap_cache.get(p["symbol"])
            if idx is None:
                idx = snap_cache[p["symbol"]] = SnapshotIndex(
                    con.execute("SELECT * FROM market_snapshots WHERE symbol=? ORDER BY timestamp", (p["symbol"],)).fetchall())
            for f in fills:
                fills_total += 1
                ok = idx.at_or_before(_ts(f["execution_time"]), tol_s, need_quote=True) is not None
                fills_missing_mid += 0 if ok else 1
                m = miss_by_source.setdefault(f["source"], [0, 0])
                m[0] += 1
                m[1] += 0 if ok else 1
        # C15 không dùng snapshot tương lai + C16 chưa có kết quả
        row = con.execute("SELECT result_json FROM tca_results WHERE parent_order_id=?", (pid,)).fetchone()
        if row is None:
            if fills and p["arrival_price"] is not None and p["evaluation_price"] is not None:
                add(WARN, "C16_no_tca_result", pid, "có fill và đủ benchmark nhưng chưa có kết quả TCA")
        else:
            tr = json.loads(row["result_json"]).get("trace") or {}
            ts_of = {r["snapshot_id"]: r["timestamp"] for r in con.execute(
                "SELECT snapshot_id, timestamp FROM market_snapshots WHERE symbol=?", (p["symbol"],))}
            fill_t = {f["fill_id"]: f["execution_time"] for f in fills}
            for fid, sid in (tr.get("fill_midpoint_snapshots") or {}).items():
                if sid and fid in fill_t and sid in ts_of and _ts(ts_of[sid]) > _ts(fill_t[fid]):
                    add(ERROR, "C15_future_snapshot", pid, f"midpoint của {fid} lấy từ snapshot SAU thời điểm khớp")
            sid = tr.get("arrival_snapshot")
            if sid and p["arrival_time"] and sid in ts_of and _ts(ts_of[sid]) > _ts(p["arrival_time"]):
                add(ERROR, "C15_future_snapshot", pid, "snapshot arrival nằm SAU arrival_time")
            vs = tr.get("vwap_snapshots")
            if vs and fills and all(v in ts_of for v in vs) and max(_ts(ts_of[v]) for v in vs) > _ts(fills[-1]["execution_time"]):
                add(ERROR, "C15_future_snapshot", pid, "snapshot VWAP nằm SAU fill cuối")

    rate = fills_missing_mid / fills_total if fills_total else None
    if rate and rate > 0.05:
        add(WARN, "C13_missing_snapshot_rate", None,
            f"{fills_missing_mid}/{fills_total} fill ({rate:.1%}) không có snapshot hai chiều trong {tol_s}s trước đó")
    return {"issues": [i.to_dict() for i in issues], "provenance": prov,
            "fills_total": fills_total, "fills_missing_snapshot": fills_missing_mid,
            "missing_snapshot_rate": rate,
            "missing_snapshot_rate_by_source": {k: (v[1] / v[0] if v[0] else None) for k, v in miss_by_source.items()}}
