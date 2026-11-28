"""Tính lại TCA bằng đường code ĐỘC LẬP với engine (số học chính xác Fraction, truy vấn SQL riêng cho snapshot)
rồi so với kết quả đã lưu trong tca_results. Đây là bước "so với tính tay độc lập" trong spec."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from fractions import Fraction as F
from typing import Optional

TOL_S_DEFAULT = 60
METRICS = ("executed_qty", "unfilled_qty", "fill_rate_pct", "average_execution_price", "delay_cost",
           "execution_cost", "opportunity_cost", "explicit_cost", "implementation_shortfall",
           "implementation_shortfall_bps", "quoted_spread_bps", "effective_spread_bps", "vwap_cost_bps")


def _asof(con, symbol, ts: datetime, tol_s, quote=False, volume=False):
    q = "SELECT * FROM market_snapshots WHERE symbol=? AND timestamp<=?"
    if quote:
        q += " AND bid_price_1>0 AND ask_price_1>=bid_price_1"
    if volume:
        q += " AND total_volume IS NOT NULL AND total_value IS NOT NULL"
    r = con.execute(q + " ORDER BY timestamp DESC LIMIT 1", (symbol, ts.isoformat(timespec="microseconds"))).fetchone()
    if r is None or ts - datetime.fromisoformat(r["timestamp"]) > timedelta(seconds=tol_s):
        return None
    return r


def recompute(con: sqlite3.Connection, parent_order_id: str, tol_s: int = TOL_S_DEFAULT) -> dict:
    con.row_factory = sqlite3.Row
    p = con.execute("SELECT * FROM parent_orders WHERE parent_order_id=?", (parent_order_id,)).fetchone()
    fills = con.execute("""SELECT f.* FROM execution_fills f JOIN child_orders c USING (child_order_id)
                           WHERE c.parent_order_id=? ORDER BY f.execution_time, f.fill_id""",
                        (parent_order_id,)).fetchall()
    s = 1 if p["side"] == "BUY" else -1
    Q, Pd, Pa, Pt = F(int(p["target_qty"])), F(p["decision_price"]), F(p["arrival_price"]), F(p["evaluation_price"])
    qs = [F(int(f["execution_qty"])) for f in fills]
    px = [F(f["execution_price"]) for f in fills]
    fee = sum((F(f["commission"] or 0) + F(f["tax"] or 0) + F(f["other_fees"] or 0) for f in fills), F(0))
    ex = sum(qs, F(0))
    un = Q - ex
    IS = s * (sum((q * (P - Pd) for q, P in zip(qs, px)), F(0)) + un * (Pt - Pd)) + fee
    out = {
        "executed_qty": float(ex), "unfilled_qty": float(un), "fill_rate_pct": float(ex / Q * 100),
        "average_execution_price": float(sum((q * P for q, P in zip(qs, px)), F(0)) / ex) if ex else None,
        "delay_cost": float(s * Q * (Pa - Pd)),
        "execution_cost": float(s * sum((q * (P - Pa) for q, P in zip(qs, px)), F(0))),
        "opportunity_cost": float(s * un * (Pt - Pa)), "explicit_cost": float(fee),
        "implementation_shortfall": float(IS), "implementation_shortfall_bps": float(IS / (Q * Pd) * 10_000),
        "quoted_spread_bps": None, "effective_spread_bps": None, "vwap_cost_bps": None}

    sa = _asof(con, p["symbol"], datetime.fromisoformat(p["arrival_time"]), tol_s, quote=True)
    if sa is not None:
        b, a = F(sa["bid_price_1"]), F(sa["ask_price_1"])
        out["quoted_spread_bps"] = float((a - b) / ((a + b) / 2) * 10_000)

    num = den = F(0)
    for f, q, P in zip(fills, qs, px):
        m = _asof(con, p["symbol"], datetime.fromisoformat(f["execution_time"]), tol_s, quote=True)
        if m is not None:
            mid = (F(m["bid_price_1"]) + F(m["ask_price_1"])) / 2
            num += q * (2 * s * (P - mid) / mid * 10_000)
            den += q
    if den:
        out["effective_spread_bps"] = float(num / den)

    if fills and ex:
        s0 = _asof(con, p["symbol"], datetime.fromisoformat(p["arrival_time"]), tol_s, volume=True)
        s1 = _asof(con, p["symbol"], datetime.fromisoformat(fills[-1]["execution_time"]), tol_s, volume=True)
        if s0 and s1 and s1["total_volume"] > s0["total_volume"] \
                and datetime.fromisoformat(s1["timestamp"]) > datetime.fromisoformat(s0["timestamp"]):
            vwap = (F(s1["total_value"]) - F(s0["total_value"])) / (F(s1["total_volume"]) - F(s0["total_volume"]))
            avg = sum((q * P for q, P in zip(qs, px)), F(0)) / ex
            out["vwap_cost_bps"] = float(s * (avg - vwap) / vwap * 10_000)
    return out


def compare(stored: dict, indep: dict, rel: float = 1e-9, abs_: float = 1e-6) -> list[dict]:
    diffs = []
    for k in METRICS:
        a, b = stored.get(k), indep.get(k)
        if a is None and b is None:
            continue
        if a is None or b is None:
            diffs.append({"metric": k, "stored": a, "independent": b})
        elif abs(a - b) > max(abs_, rel * max(abs(a), abs(b))):
            diffs.append({"metric": k, "stored": a, "independent": b})
    return diffs


def verify_all(con: sqlite3.Connection, tol_s: int = TOL_S_DEFAULT) -> dict:
    """Đối chiếu mọi parent order đã có kết quả TCA. Trả về tổng hợp + danh sách lệch."""
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT parent_order_id, result_json FROM tca_results ORDER BY parent_order_id").fetchall()
    mism, n_ok, errors = [], 0, []
    for r in rows:
        pid = r["parent_order_id"]
        try:
            d = compare(json.loads(r["result_json"]), recompute(con, pid, tol_s))
        except Exception as e:
            errors.append({"parent_order_id": pid, "error": f"{type(e).__name__}: {e}"})
            continue
        if d:
            mism.append({"parent_order_id": pid, "diffs": d})
        else:
            n_ok += 1
    return {"checked": len(rows), "matched": n_ok, "mismatched": mism, "errors": errors}
