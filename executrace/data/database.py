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
CREATE TABLE IF NOT EXISTS market_observations (
 observation_id TEXT PRIMARY KEY, symbol TEXT NOT NULL,
 data_timestamp TEXT, received_at TEXT NOT NULL,
 last_price REAL, bid_price REAL, ask_price REAL,
 open_price REAL, high_price REAL, low_price REAL, volume REAL,
 source TEXT NOT NULL, source_type TEXT NOT NULL,
 observation_kind TEXT NOT NULL, data_quality_status TEXT NOT NULL,
 market_session TEXT NOT NULL DEFAULT 'unknown'
);
CREATE INDEX IF NOT EXISTS idx_market_observations_symbol_time
 ON market_observations(symbol, data_timestamp, received_at);
CREATE TABLE IF NOT EXISTS post_trade_observations (
 observation_id TEXT PRIMARY KEY,
 parent_order_id TEXT NOT NULL REFERENCES parent_orders(parent_order_id),
 symbol TEXT NOT NULL, observation_horizon TEXT NOT NULL,
 observation_time TEXT NOT NULL, reference_price REAL NOT NULL, last_price REAL,
 bid_price REAL, ask_price REAL, source TEXT NOT NULL,
 source_type TEXT NOT NULL,
 data_timestamp TEXT, received_at TEXT NOT NULL,
 data_quality_status TEXT NOT NULL, market_session TEXT NOT NULL,
 market_observation_id TEXT NOT NULL REFERENCES market_observations(observation_id),
 UNIQUE(parent_order_id, observation_horizon, market_observation_id)
);
CREATE INDEX IF NOT EXISTS idx_post_trade_parent_horizon
 ON post_trade_observations(parent_order_id, observation_horizon);
"""


def initialize_database(path=None):
    if path is None:
        from executrace.config import get_db_path
        path = get_db_path()
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    try:
        conn.executescript(SCHEMA)
    finally:
        conn.close()
    return str(target)


def connect(path=None):
    """Kết nối SQLite với foreign key bật và row dạng dict; tự tạo DB nếu chưa có."""
    target = initialize_database(path)
    con = sqlite3.connect(target)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con
