import sqlite3
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS parent_orders (
 parent_order_id TEXT PRIMARY KEY, account_id TEXT, symbol TEXT NOT NULL,
 side TEXT NOT NULL CHECK(side IN ('BUY','SELL')),
 target_qty INTEGER NOT NULL CHECK(target_qty > 0),
 decision_price REAL NOT NULL CHECK(decision_price > 0),
 decision_time TEXT NOT NULL, arrival_price REAL, arrival_time TEXT,
 evaluation_price REAL, evaluation_time TEXT, status TEXT DEFAULT 'OPEN',
 source TEXT NOT NULL DEFAULT 'USER_INPUT'
);
CREATE TABLE IF NOT EXISTS child_orders (
 child_order_id TEXT PRIMARY KEY,
 parent_order_id TEXT NOT NULL REFERENCES parent_orders(parent_order_id),
 neo_order_id TEXT, order_type TEXT, order_qty INTEGER NOT NULL,
 limit_price REAL, submit_time TEXT, last_update_time TEXT,
 order_status TEXT, source TEXT NOT NULL DEFAULT 'SIMULATED'
);
CREATE TABLE IF NOT EXISTS execution_fills (
 fill_id TEXT PRIMARY KEY,
 child_order_id TEXT NOT NULL REFERENCES child_orders(child_order_id),
 execution_time TEXT NOT NULL, execution_price REAL NOT NULL,
 execution_qty INTEGER NOT NULL, commission REAL DEFAULT 0,
 tax REAL DEFAULT 0, other_fees REAL DEFAULT 0,
 source TEXT NOT NULL DEFAULT 'SIMULATED'
);
CREATE TABLE IF NOT EXISTS market_snapshots (
 snapshot_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, timestamp TEXT NOT NULL,
 bid_price_1 REAL, bid_volume_1 INTEGER, ask_price_1 REAL,
 ask_volume_1 INTEGER, last_price REAL, total_volume INTEGER,
 total_value REAL, source TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tca_results (
 parent_order_id TEXT PRIMARY KEY REFERENCES parent_orders(parent_order_id),
 methodology_version TEXT NOT NULL, result_json TEXT NOT NULL,
 calculation_time TEXT NOT NULL
);
"""


def initialize_database(path=None):
    if path is None:
        from executrace.config import get_db_path
        path = get_db_path()
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(target) as conn:
        conn.executescript(SCHEMA)
    return str(target)


def connect(path=None):
    """Kết nối SQLite với foreign key bật và row dạng dict; tự tạo DB nếu chưa có."""
    target = initialize_database(path)
    con = sqlite3.connect(target)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con
