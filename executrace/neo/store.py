"""Ghi dữ liệu NEO vào SQLite theo schema trong spec (parent_orders, child_orders,
execution_fills, market_snapshots). Thêm 2 bảng phụ: neo_raw_events (audit/replay) và
neo_order_links (gắn neo_order_id -> parent_order_id). Thời gian lưu dạng ISO, giờ VN, không offset."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Iterable, Optional

from ..market_data import MarketObservation, as_iso, observation_id
from ..data.database import initialize_database
from .models import OrderEvent, SnapshotRecord

AUX_SCHEMA = """
CREATE TABLE IF NOT EXISTS neo_raw_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    stream TEXT NOT NULL,
    received_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL,          -- PROCESSED | REJECTED | PENDING_LINK | DUPLICATE
    reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_raw_status ON neo_raw_events(status);
CREATE TABLE IF NOT EXISTS neo_order_links (
    neo_order_id TEXT PRIMARY KEY,
    parent_order_id TEXT NOT NULL,
    linked_by TEXT NOT NULL,       -- MANUAL | AUTO
    linked_at TEXT NOT NULL
);
"""


def _iso(ts: datetime) -> str:
    return ts.isoformat(timespec="microseconds")


class IngestStore:
    def __init__(self, db_path: str):
        self.db_path = db_path
        initialize_database(db_path)
        self.con = sqlite3.connect(db_path, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA foreign_keys=ON")  # dashboard đọc song song khi stream đang ghi
        self.con.executescript(AUX_SCHEMA)
        self.con.commit()

    def close(self) -> None:
        self.con.close()

    # ---------------------------------------------------------------- raw log
    def log_raw(self, stream: str, payload: dict, status: str, reason: Optional[str] = None,
                received_at: Optional[str] = None) -> int:
        cur = self.con.execute(
            "INSERT INTO neo_raw_events (stream, received_at, payload_json, status, reason) VALUES (?,?,?,?,?)",
            (stream, received_at or datetime.now().isoformat(timespec="seconds"),
             json.dumps(payload, ensure_ascii=False, default=str), status, reason))
        self.con.commit()
        return cur.lastrowid

    def set_raw_status(self, event_id: int, status: str, reason: Optional[str] = None) -> None:
        self.con.execute("UPDATE neo_raw_events SET status=?, reason=? WHERE event_id=?",
                         (status, reason, event_id))
        self.con.commit()

    def pending_events(self):
        return self.con.execute(
            "SELECT * FROM neo_raw_events WHERE status='PENDING_LINK' ORDER BY event_id").fetchall()

    # -------------------------------------------------------------- snapshots
    def insert_snapshot(self, s: SnapshotRecord) -> bool:
        cur = self.con.execute(
            """INSERT OR IGNORE INTO market_snapshots
               (snapshot_id, symbol, timestamp, bid_price_1, bid_volume_1, ask_price_1, ask_volume_1,
                last_price, total_volume, total_value, source)
               VALUES (?,?,?,?,?,?,?,?,?,?,'NEO')""",
            (s.snapshot_id, s.symbol, _iso(s.timestamp), s.bid_price_1, s.bid_volume_1, s.ask_price_1,
             s.ask_volume_1, s.last_price, s.total_volume, s.total_value))
        self.con.commit()
        return cur.rowcount == 1

    def insert_market_observation(self, record: MarketObservation) -> bool:
        return self.insert_market_observations([record]) == 1

    def insert_market_observations(self, records: Iterable[MarketObservation]) -> int:
        values = [
            (observation_id(record), record.symbol, as_iso(record.data_timestamp), as_iso(record.received_at),
             record.last_price, record.bid_price, record.ask_price, record.open_price, record.high_price,
             record.low_price, record.volume, record.source, record.source_type, record.observation_kind,
             record.data_quality_status, record.market_session)
            for record in records
        ]
        if not values:
            return 0
        before = self.con.total_changes
        cur = self.con.execute(
            """INSERT OR IGNORE INTO market_observations
               (observation_id, symbol, data_timestamp, received_at, last_price, bid_price, ask_price,
                open_price, high_price, low_price, volume, source, source_type, observation_kind,
                data_quality_status, market_session)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            values[0],
        ) if len(values) == 1 else self.con.executemany(
            """INSERT OR IGNORE INTO market_observations
               (observation_id, symbol, data_timestamp, received_at, last_price, bid_price, ask_price,
                open_price, high_price, low_price, volume, source, source_type, observation_kind,
                data_quality_status, market_session)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            values,
        )
        self.con.commit()
        return self.con.total_changes - before

    def insert_post_trade_observation(self, row: dict) -> bool:
        cur = self.con.execute(
            """INSERT OR IGNORE INTO post_trade_observations
               (observation_id, parent_order_id, symbol, observation_horizon, observation_time,
                reference_price, last_price, bid_price, ask_price, source, source_type, data_timestamp, received_at,
                data_quality_status, market_session, market_observation_id)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            tuple(row[key] for key in (
                "observation_id", "parent_order_id", "symbol", "observation_horizon", "observation_time",
                "reference_price", "last_price", "bid_price", "ask_price", "source", "source_type", "data_timestamp",
                "received_at", "data_quality_status", "market_session", "market_observation_id")))
        self.con.commit()
        return cur.rowcount == 1

    def last_snapshot_at_or_before(self, symbol: str, ts: datetime):
        """Chỉ lấy snapshot tại hoặc TRƯỚC ts (không dùng thông tin tương lai)."""
        return self.con.execute(
            "SELECT * FROM market_snapshots WHERE symbol=? AND timestamp<=? ORDER BY timestamp DESC LIMIT 1",
            (symbol, _iso(ts))).fetchone()

    # ---------------------------------------------------------------- parents
    def get_parent(self, parent_order_id: str):
        return self.con.execute("SELECT * FROM parent_orders WHERE parent_order_id=?",
                                (parent_order_id,)).fetchone()

    def update_parent(self, parent_order_id: str, **fields) -> None:
        allowed = {"arrival_price", "arrival_time", "evaluation_price", "status"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"Không được cập nhật: {bad}")
        sets = ", ".join(f"{k}=?" for k in fields)
        self.con.execute(f"UPDATE parent_orders SET {sets} WHERE parent_order_id=?",
                         (*fields.values(), parent_order_id))
        self.con.commit()

    def link(self, neo_order_id: str, parent_order_id: str, by: str = "MANUAL") -> None:
        if self.get_parent(parent_order_id) is None:
            raise KeyError(f"Không có parent order {parent_order_id}")
        self.con.execute(
            "INSERT OR REPLACE INTO neo_order_links VALUES (?,?,?,?)",
            (neo_order_id, parent_order_id, by, datetime.now().isoformat(timespec="seconds")))
        self.con.commit()

    def resolve_parent(self, ev: OrderEvent, auto_link: bool) -> Optional[str]:
        row = self.con.execute("SELECT parent_order_id FROM neo_order_links WHERE neo_order_id=?",
                               (ev.neo_order_id,)).fetchone()
        if row:
            return row[0]
        row = self.con.execute("SELECT parent_order_id FROM child_orders WHERE neo_order_id=?",
                               (ev.neo_order_id,)).fetchone()
        if row:
            return row[0]
        if not auto_link:
            return None
        ts = _iso(ev.submit_time or ev.update_time)
        sql = ("SELECT parent_order_id FROM parent_orders WHERE symbol=? AND side=? AND status='OPEN' "
               "AND decision_time<=? AND (evaluation_time IS NULL OR evaluation_time>=?)")
        args = [ev.symbol, ev.side, ts, ts]
        if ev.account_id:
            sql += " AND account_id=?"
            args.append(ev.account_id)
        cands = [r[0] for r in self.con.execute(sql, args).fetchall()]
        if len(cands) != 1:   # 0 hoặc mơ hồ -> không đoán
            return None
        self.link(ev.neo_order_id, cands[0], by="AUTO")
        return cands[0]

    # ----------------------------------------------------------- child & fills
    def upsert_child(self, ev: OrderEvent, parent_order_id: str) -> str:
        cid = f"CO-{ev.neo_order_id}"
        self.con.execute(
            """INSERT INTO child_orders
               (child_order_id, parent_order_id, neo_order_id, order_type, order_qty, limit_price,
                submit_time, last_update_time, order_status, source)
               VALUES (?,?,?,?,?,?,?,?,?,'NEO')
               ON CONFLICT(child_order_id) DO UPDATE SET
                 order_status=excluded.order_status, last_update_time=excluded.last_update_time
               WHERE excluded.last_update_time >= child_orders.last_update_time""",
            (cid, parent_order_id, ev.neo_order_id, ev.order_type, ev.order_qty, ev.limit_price,
             _iso(ev.submit_time or ev.update_time), _iso(ev.update_time), ev.status))
        self.con.commit()
        return cid

    def insert_fill(self, fill_id, child_order_id, time, price, qty, commission, tax, other_fees) -> bool:
        cur = self.con.execute(
            """INSERT OR IGNORE INTO execution_fills
               (fill_id, child_order_id, execution_time, execution_price, execution_qty,
                commission, tax, other_fees, source) VALUES (?,?,?,?,?,?,?,?,'NEO')""",
            (fill_id, child_order_id, _iso(time), price, qty, commission, tax, other_fees))
        self.con.commit()
        return cur.rowcount == 1

    def filled_qty(self, parent_order_id: str) -> float:
        r = self.con.execute(
            """SELECT COALESCE(SUM(f.execution_qty),0) FROM execution_fills f
               JOIN child_orders c USING (child_order_id) WHERE c.parent_order_id=?""",
            (parent_order_id,)).fetchone()
        return float(r[0])

    def filled_qty_child(self, child_order_id: str) -> float:
        r = self.con.execute("SELECT COALESCE(SUM(execution_qty),0) FROM execution_fills WHERE child_order_id=?",
                             (child_order_id,)).fetchone()
        return float(r[0])
