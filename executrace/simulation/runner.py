"""Chạy mô phỏng hàng loạt và ghi vào DB (mọi bản ghi source = SIMULATED, parent_order_id bắt đầu bằng 'SIM-')."""
from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Callable, Optional

from ..analytics.service import TCAUnavailable, recalculate
from ..data.database import connect
from .engine import SIM_FEES, SimOrder, simulate_order
from .scenarios import SCENARIOS, SCENARIO_BY_KEY

SIM_DAY = date(2026, 1, 5)   # ngày cố định để kết quả tái lập được

SIM_ORDERS_DDL = """CREATE TABLE IF NOT EXISTS sim_orders (
    parent_order_id TEXT PRIMARY KEY REFERENCES parent_orders(parent_order_id),
    scenario TEXT NOT NULL, seed INTEGER NOT NULL, params_json TEXT NOT NULL)"""


def ensure_sim_tables(con: sqlite3.Connection) -> None:
    con.execute(SIM_ORDERS_DDL)


def clear_simulated(con: sqlite3.Connection) -> None:
    """Xoá dữ liệu mô phỏng cũ (id bắt đầu 'SIM-') để chạy lại là idempotent. Không đụng dữ liệu NEO/USER_INPUT/DEMO."""
    ensure_sim_tables(con)
    for sql in ("DELETE FROM tca_results WHERE parent_order_id LIKE 'SIM-%'",
                "DELETE FROM execution_fills WHERE fill_id LIKE 'SIM-%'",
                "DELETE FROM child_orders WHERE child_order_id LIKE 'SIM-%'",
                """DELETE FROM post_trade_observations
                   WHERE parent_order_id LIKE 'SIM-%'
                      OR market_observation_id IN
                         (SELECT observation_id FROM market_observations WHERE source='SIMULATED')""",
                "DELETE FROM market_observations WHERE source='SIMULATED'",
                "DELETE FROM market_snapshots WHERE snapshot_id LIKE 'SIM-%'",
                "DELETE FROM sim_orders WHERE parent_order_id LIKE 'SIM-%'",
                "DELETE FROM parent_orders WHERE parent_order_id LIKE 'SIM-%'"):
        con.execute(sql)


def _insert(con: sqlite3.Connection, o: SimOrder) -> None:
    def ins(table, rows):
        if rows:
            cols = list(rows[0])
            con.executemany(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                            [tuple(r[c] for c in cols) for r in rows])
    ins("parent_orders", [o.parent])
    con.execute("INSERT INTO sim_orders VALUES (?,?,?,?)",
                (o.parent["parent_order_id"], o.meta["scenario"], o.meta["seed"], json.dumps(o.meta)))
    ins("child_orders", o.children)
    ins("execution_fills", o.fills)
    ins("market_snapshots", o.snapshots)
    con.executemany(
        """INSERT OR IGNORE INTO market_observations
           (observation_id, symbol, data_timestamp, received_at, last_price, bid_price, ask_price,
            open_price, high_price, low_price, volume, source, source_type, observation_kind,
            data_quality_status, market_session)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [
            (
                f"{row['snapshot_id']}-OBS", row["symbol"], row["timestamp"], row["timestamp"],
                row["last_price"], row["bid_price_1"], row["ask_price_1"], None, None, None,
                row["total_volume"], "SIMULATED", "simulated", "quote", "simulated", "unknown",
            )
            for row in o.snapshots
        ],
    )


def plan(n: int, scenario_keys=None) -> list[tuple]:
    """Phân bổ n lệnh đều qua các kịch bản; chiều BUY/SELL luân phiên trong từng kịch bản."""
    scs = [SCENARIO_BY_KEY[k] for k in scenario_keys] if scenario_keys else list(SCENARIOS)
    seen: dict[str, int] = {}
    out = []
    for i in range(n):
        sc = scs[i % len(scs)]
        k = seen.get(sc.key, 0)
        seen[sc.key] = k + 1
        out.append((i + 1, sc, "BUY" if k % 2 == 0 else "SELL"))
    return out


def run_simulation(n: int = 100, seed: int = 42, db: Optional[str] = None, scenario_keys=None,
                   fees=SIM_FEES, progress: Optional[Callable[[int, int], None]] = None) -> list[dict]:
    con = connect(db)
    summary = []
    try:
        clear_simulated(con)
        con.commit()
        for i, sc, side in plan(n, scenario_keys):
            o = simulate_order(sc, i, seed, side, SIM_DAY, fees)
            with con:
                _insert(con, o)
            row = {"parent_order_id": o.parent["parent_order_id"], "scenario": sc.key, "side": side,
                   "status": o.parent["status"]}
            try:
                r = recalculate(con, o.parent["parent_order_id"])
                row.update(is_bps=r["implementation_shortfall_bps"], fill_rate_pct=r["fill_rate_pct"], error=None)
            except TCAUnavailable as e:
                row.update(is_bps=None, fill_rate_pct=None, error=str(e))
            summary.append(row)
            if progress:
                progress(i, n)
    finally:
        con.close()
    return summary
