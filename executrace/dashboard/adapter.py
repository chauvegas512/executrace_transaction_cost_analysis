"""Adapter giữa dashboard (Phase 2) và backend: đọc/ghi DB theo schema Phase 1 và gọi engine qua
executrace.analytics.service. Không còn bước "nối tay": đường dẫn DB lấy từ executrace.config."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import uuid
from datetime import datetime

import pandas as pd

from executrace.analytics.service import TCAUnavailable  # noqa: F401  (dashboard dùng để bắt lỗi thiếu dữ liệu)
from executrace.analytics.service import (
    collect_post_trade_observations as _collect_post_trade_observations,
    compute_order_tca_at_horizon as _compute_order_tca_at_horizon,
    recalculate as _service_recalculate,
)
from executrace.config import get_db_path
from executrace.market_data import MarketObservation

# Mỗi key dashboard dùng có danh sách tên khả dĩ trong result_json (lấy tên đầu tiên có mặt); tên thật của engine đứng đầu hoặc có trong danh sách.
KEYS = {
    "is_vnd": ["is_vnd", "implementation_shortfall", "implementation_shortfall_vnd", "is", "IS"],
    "is_bps": ["is_bps", "implementation_shortfall_bps", "is_in_bps"],
    "delay_cost": ["delay_cost", "delay_cost_vnd", "delay"],
    "execution_cost": ["execution_cost", "execution_cost_vnd"],
    "opportunity_cost": ["opportunity_cost", "opportunity_cost_vnd"],
    "explicit_cost": ["explicit_cost", "explicit_cost_vnd", "fees", "total_fees"],
    "avg_price": ["avg_price", "average_execution_price", "avg_execution_price", "average_price"],
    "executed_qty": ["executed_qty", "exec_qty", "filled_qty"],
    "unfilled_qty": ["unfilled_qty", "remaining_qty"],
    "fill_rate": ["fill_rate", "fill_rate_pct", "fill_rate_percent"],   # đơn vị %
    "quoted_spread_bps": ["quoted_spread_bps", "quoted_spread"],
    "effective_spread_bps": ["effective_spread_bps", "effective_spread"],
    "vwap_cost_bps": ["vwap_cost_bps", "vwap_cost"],
    "impact_proxy_bps": ["impact_proxy_bps", "post_trade_impact_proxy_bps", "impact_proxy"],
    "warnings": ["warnings", "flags"],
    "recommendations": ["recommendations"],
    "methodology_version": ["methodology_version"],
}


def _conn() -> sqlite3.Connection:
    con = sqlite3.connect(get_db_path())
    con.execute("PRAGMA foreign_keys = ON")
    con.row_factory = sqlite3.Row
    return con


def _df(sql: str, params: tuple = ()) -> pd.DataFrame:
    con = _conn()
    try:
        return pd.read_sql_query(sql, con, params=params)
    finally:
        con.close()


def _to_dt(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    for c in cols:
        if c in df.columns:
            df[c] = pd.to_datetime(df[c], errors="coerce")
    return df


# ---------------------------------------------------------------- đọc dữ liệu
def load_parents() -> pd.DataFrame:
    has_sim = _df("SELECT name FROM sqlite_master WHERE type='table' AND name='sim_orders'")
    if has_sim.empty:
        df = _df("""SELECT p.*, NULL AS scenario,
                           EXISTS(SELECT 1 FROM tca_results t
                                  WHERE t.parent_order_id=p.parent_order_id) AS has_tca_result,
                           (SELECT COUNT(*) FROM execution_fills f
                            JOIN child_orders c USING (child_order_id)
                            WHERE c.parent_order_id=p.parent_order_id AND f.source='NEO') AS neo_fill_count
                    FROM parent_orders p ORDER BY decision_time DESC, parent_order_id""")
    else:
        df = _df("""SELECT p.*, s.scenario,
                           EXISTS(SELECT 1 FROM tca_results t
                                  WHERE t.parent_order_id=p.parent_order_id) AS has_tca_result,
                           (SELECT COUNT(*) FROM execution_fills f
                            JOIN child_orders c USING (child_order_id)
                            WHERE c.parent_order_id=p.parent_order_id AND f.source='NEO') AS neo_fill_count
                    FROM parent_orders p LEFT JOIN sim_orders s USING (parent_order_id)
                    ORDER BY p.decision_time DESC, p.parent_order_id""")
    return _to_dt(df, ["decision_time", "arrival_time", "evaluation_time"])


def load_bundle(parent_order_id: str) -> dict:
    parent = _df("SELECT * FROM parent_orders WHERE parent_order_id = ?", (parent_order_id,))
    if parent.empty:
        raise KeyError(parent_order_id)
    parent = _to_dt(parent, ["decision_time", "arrival_time", "evaluation_time"])
    p = parent.iloc[0].to_dict()

    children = _df("SELECT * FROM child_orders WHERE parent_order_id = ? ORDER BY submit_time",
                   (parent_order_id,))
    children = _to_dt(children, ["submit_time", "last_update_time"])

    fills = _df(
        """SELECT f.*, c.parent_order_id
           FROM execution_fills f JOIN child_orders c USING (child_order_id)
           WHERE c.parent_order_id = ? ORDER BY f.execution_time""",
        (parent_order_id,),
    )
    fills = _to_dt(fills, ["execution_time"])
    if not fills.empty:
        fills["fees"] = fills[["commission", "tax", "other_fees"]].fillna(0).sum(axis=1)
        fills["notional"] = fills["execution_price"] * fills["execution_qty"]

    # snapshots: từ decision_time đến evaluation_time (hoặc fill cuối)
    t0 = p["decision_time"]
    t1 = p.get("evaluation_time")
    if pd.isna(t1) and not fills.empty:
        t1 = fills["execution_time"].max()
    snaps = _df("SELECT * FROM market_snapshots WHERE symbol = ? ORDER BY timestamp", (p["symbol"],))
    snaps = _to_dt(snaps, ["timestamp"])
    if not snaps.empty and pd.notna(t0):
        snaps = snaps[snaps["timestamp"] >= t0]
        if pd.notna(t1):
            snaps = snaps[snaps["timestamp"] <= t1 + pd.Timedelta(minutes=5)]
    if not snaps.empty:
        snaps["mid"] = (snaps["bid_price_1"] + snaps["ask_price_1"]) / 2
        snaps["spread_bps"] = (snaps["ask_price_1"] - snaps["bid_price_1"]) / snaps["mid"] * 1e4

    return {"parent": p, "children": children, "fills": fills, "snapshots": snaps}


def load_post_trade_observations(parent_order_id: str) -> pd.DataFrame:
    df = _df(
        """SELECT * FROM post_trade_observations WHERE parent_order_id=?
           ORDER BY observation_horizon, data_timestamp, received_at""",
        (parent_order_id,),
    )
    return _to_dt(df, ["received_at"])


def load_market_observations(symbol: str, start_time: datetime, end_time: datetime) -> pd.DataFrame:
    df = _df(
        """SELECT * FROM market_observations
           WHERE symbol=? AND COALESCE(data_timestamp, received_at)>=?
             AND COALESCE(data_timestamp, received_at)<=?
           ORDER BY COALESCE(data_timestamp, received_at), received_at""",
        (symbol.upper(), start_time.isoformat(), end_time.isoformat()),
    )
    return _to_dt(df, ["data_timestamp", "received_at"])


def import_market_observations(records: list[MarketObservation]) -> int:
    from executrace.neo.store import IngestStore

    store = IngestStore(get_db_path())
    try:
        return store.insert_market_observations(records)
    finally:
        store.close()


def load_result(parent_order_id: str) -> dict | None:
    df = _df(
        "SELECT result_json, methodology_version, calculation_time FROM tca_results "
        "WHERE parent_order_id = ? ORDER BY calculation_time DESC LIMIT 1",
        (parent_order_id,),
    )
    if df.empty:
        return None
    raw = json.loads(df.iloc[0]["result_json"])
    out = {k: next((raw[c] for c in cands if c in raw), None) for k, cands in KEYS.items()}
    out["_raw"] = raw
    out["warnings"] = out.get("warnings") or []
    out["methodology_version"] = out.get("methodology_version") or df.iloc[0]["methodology_version"]
    out["calculation_time"] = df.iloc[0]["calculation_time"]
    return out


def provenance(bundle: dict) -> dict[str, int]:
    """Đếm số bản ghi theo nguồn: NEO / SIMULATED / USER_INPUT."""
    counts: dict[str, int] = {}
    for name in ("children", "fills", "snapshots"):
        df = bundle[name]
        if not df.empty and "source" in df.columns:
            for s, n in df["source"].value_counts().items():
                counts[s] = counts.get(s, 0) + int(n)
    src = bundle["parent"].get("source")
    if src:
        counts[src] = counts.get(src, 0) + 1
    return counts


def quality_flags(bundle: dict) -> list[str]:
    """Kiểm tra nhẹ ở tầng hiển thị (engine Phase 1 vẫn là nguồn chính cho validation)."""
    p, fills, snaps = bundle["parent"], bundle["fills"], bundle["snapshots"]
    flags = []
    for k, label in (("decision_price", "decision"), ("arrival_price", "arrival"),
                     ("evaluation_price", "evaluation")):
        if pd.isna(p.get(k)):
            flags.append(f"Thiếu {label} price.")
    if not fills.empty:
        if fills["execution_qty"].sum() > p["target_qty"]:
            flags.append("Tổng khớp vượt target quantity.")
        if (fills["execution_price"] <= 0).any() or (fills["execution_qty"] <= 0).any():
            flags.append("Có fill với giá hoặc khối lượng không dương.")
        if fills["fill_id"].duplicated().any():
            flags.append("Có fill_id trùng lặp.")
        if snaps.empty:
            flags.append("Không có market snapshot nào trong khoảng thời gian lệnh.")
        else:
            # tỷ lệ fill có snapshot trong 60s trước đó (không dùng snapshot tương lai)
            s = snaps[["timestamp"]].sort_values("timestamp")
            m = pd.merge_asof(fills.sort_values("execution_time")[["execution_time"]], s,
                              left_on="execution_time", right_on="timestamp",
                              tolerance=pd.Timedelta(seconds=60))
            miss = m["timestamp"].isna().mean()
            if miss > 0:
                flags.append(f"{miss:.0%} fill không có snapshot trong 60 giây trước đó.")
    else:
        flags.append("Lệnh chưa có fill nào.")
    return flags


# ------------------------------------------------------------------- ghi dữ liệu
def insert_parent(symbol, side, target_qty, decision_price, decision_time,
                  evaluation_time, account_id="DEFAULT") -> str:
    """Tạo parent order (source = USER_INPUT). Arrival price/time để trống đến khi có snapshot."""
    pid = f"PO-{datetime.now():%Y%m%d}-{uuid.uuid4().hex[:6].upper()}"
    with _conn() as con:
        con.execute(
            """INSERT INTO parent_orders
               (parent_order_id, account_id, symbol, side, target_qty, decision_price,
                decision_time, arrival_price, arrival_time, evaluation_price, evaluation_time,
                status, source)
               VALUES (?,?,?,?,?,?,?,NULL,NULL,NULL,?,?,?)""",
            (pid, account_id, symbol.upper(), side, int(target_qty), float(decision_price),
             decision_time.isoformat(), evaluation_time.isoformat(), "OPEN", "USER_INPUT"),
        )
    return pid


def latest_snapshot(symbol: str) -> dict | None:
    df = _df("SELECT * FROM market_snapshots WHERE symbol = ? AND source='NEO' ORDER BY timestamp DESC LIMIT 1",
             (symbol.upper(),))
    return None if df.empty else df.iloc[0].to_dict()


def load_neo_counts() -> dict[str, int]:
    tables = ("child_orders", "execution_fills", "market_snapshots")
    return {
        table: int(_df(f"SELECT COUNT(*) AS n FROM {table} WHERE source='NEO'").iloc[0]["n"])
        for table in tables
    }


def set_arrival_from_snapshot(parent_order_id: str, snap: dict) -> None:
    mid = (snap["bid_price_1"] + snap["ask_price_1"]) / 2
    with _conn() as con:
        con.execute("UPDATE parent_orders SET arrival_price=?, arrival_time=? WHERE parent_order_id=?",
                    (mid, str(snap["timestamp"]), parent_order_id))


# ------------------------------------------------------------------- engine
def recalculate(parent_order_id: str) -> dict:
    """Tính lại TCA bằng engine Phase 1 từ dữ liệu trong DB và lưu vào tca_results.
    Ném TCAUnavailable (kèm lý do) nếu thiếu arrival/evaluation price; không tự thay thế giá thiếu."""
    with _conn() as con:
        return _service_recalculate(con, parent_order_id)


def refresh_post_trade_observations(parent_order_id: str) -> list[dict]:
    with _conn() as con:
        return _collect_post_trade_observations(con, parent_order_id)


def calculate_horizon_tca(parent_order_id: str, horizon: str) -> dict:
    with _conn() as con:
        return _compute_order_tca_at_horizon(con, parent_order_id, horizon)
