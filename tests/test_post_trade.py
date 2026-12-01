import io
import os
import sqlite3
import tempfile
import unittest

from executrace.analytics.service import (
    collect_post_trade_observations,
    compute_order_tca_at_horizon,
)
from executrace.market_data import CsvOHLCVAdapter
from tests.helpers import Base, order


class TestCsvOHLCVAdapter(unittest.TestCase):
    def test_daily_close_is_not_promoted_to_quote_and_deduplicates(self):
        adapter = CsvOHLCVAdapter()
        csv_text = "symbol,Date,Close,Volume\nMWG,2026-11-16,25100,1200\n"
        first = adapter.read(io.StringIO(csv_text), "licensed-provider", "delayed")[0]
        second = adapter.read(io.StringIO(csv_text), "licensed-provider", "delayed")[0]

        self.assertEqual(first.observation_kind, "daily_ohlcv")
        self.assertEqual(first.last_price, 25100)
        self.assertIsNone(first.bid_price)
        self.assertIsNone(first.ask_price)
        self.assertEqual(first.market_session, "unknown")
        from executrace.market_data import observation_id
        self.assertEqual(observation_id(first), observation_id(second))

    def test_weekend_data_is_marked_non_trading_day(self):
        record = CsvOHLCVAdapter().read(
            io.StringIO("symbol,timestamp,close\nMWG,2026-11-28,25100\n"),
            "provider", "unknown",
        )[0]
        self.assertEqual(record.market_session, "non_trading_day")

    def test_invalid_ohlcv_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "high nhỏ hơn low"):
            CsvOHLCVAdapter().read(
                io.StringIO("symbol,timestamp,close,high,low\nMWG,2026-11-16T10:00:00,25000,24900,25000\n"),
                "provider", "unknown",
            )


class TestAdditiveSchemaMigration(unittest.TestCase):
    def test_existing_market_data_is_preserved_and_new_tables_are_added(self):
        from executrace.data.database import connect

        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "legacy.db")
            old = sqlite3.connect(path)
            old.execute(
                "CREATE TABLE market_snapshots (snapshot_id TEXT PRIMARY KEY, symbol TEXT, timestamp TEXT, "
                "bid_price_1 REAL, bid_volume_1 INTEGER, ask_price_1 REAL, ask_volume_1 INTEGER, "
                "last_price REAL, total_volume INTEGER, total_value REAL, source TEXT)"
            )
            old.execute("INSERT INTO market_snapshots VALUES ('S1','MWG','2026-11-16T09:00:00',NULL,NULL,NULL,NULL,25000,NULL,NULL,'NEO')")
            old.commit()
            old.close()

            con = connect(path)
            self.assertEqual(con.execute("SELECT last_price FROM market_snapshots WHERE snapshot_id='S1'").fetchone()[0], 25000)
            tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"market_observations", "post_trade_observations"}.issubset(tables))
            con.close()


class TestPostTradeObservations(Base):
    def setUp(self):
        super().setUp()
        self.store.link("N1", "PO1")
        self.ing.ingest({
            "stream": "trading",
            "payload": order(fill_qty=100, fill_price=25050, exec_id="F1",
                             fill_time="2026-11-16T09:21:00", status="PARTIALLY_FILLED"),
        })
        self.store.con.execute(
            """UPDATE parent_orders SET arrival_price=25000, arrival_time='2026-11-16T09:20:00',
               evaluation_price=25000 WHERE parent_order_id='PO1'"""
        )
        self.store.con.commit()

    def test_all_horizons_persist_without_mutating_original_benchmark(self):
        source = """symbol,timestamp,close,bid,ask,market_session
MWG,2026-11-16T09:26:00,25060,25050,25070,regular
MWG,2026-11-16T09:36:00,25070,25060,25080,regular
MWG,2026-11-16T09:51:00,25080,25070,25090,regular
MWG,2026-11-16T10:21:00,25100,25090,25110,regular
MWG,2026-11-16,25120,,,
MWG,2026-11-17,25200,,,
"""
        records = CsvOHLCVAdapter().read(io.StringIO(source), "provider", "delayed")
        self.store.insert_market_observations(records)
        self.store.con.execute(
            "INSERT INTO tca_results VALUES ('PO1','baseline','unchanged','2026-11-16T10:00:00')"
        )
        self.store.con.commit()

        outcomes = collect_post_trade_observations(self.store.con, "PO1")
        self.assertTrue(all(item["status"] == "available" for item in outcomes), outcomes)
        self.assertEqual(self.count("post_trade_observations"), 7)
        collect_post_trade_observations(self.store.con, "PO1")
        self.assertEqual(self.count("post_trade_observations"), 7)
        eod = self.store.con.execute(
            """SELECT bid_price, ask_price, data_timestamp, received_at
               FROM post_trade_observations WHERE observation_horizon='eod_close'"""
        ).fetchone()
        self.assertEqual((eod["bid_price"], eod["ask_price"]), (None, None))
        self.assertEqual(eod["data_timestamp"], "2026-11-16T00:00:00.000000")
        self.assertIsNotNone(eod["received_at"])

        alternative = compute_order_tca_at_horizon(self.store.con, "PO1", "eod_close")
        self.assertEqual(alternative["inputs"]["evaluation_price"], 25120)
        self.assertEqual(alternative["stored_evaluation_price"], 25000)
        self.assertEqual(
            self.store.con.execute("SELECT result_json FROM tca_results WHERE parent_order_id='PO1'").fetchone()[0],
            "unchanged",
        )
        self.assertEqual(self.store.get_parent("PO1")["evaluation_price"], 25000)

    def test_observation_before_horizon_or_outside_tolerance_is_not_used(self):
        rows = CsvOHLCVAdapter().read(
            io.StringIO(
                "symbol,timestamp,close,market_session\n"
                "MWG,2026-11-16T09:25:59,25060,regular\n"
                "MWG,2026-11-16T09:31:01,25070,regular\n"
            ),
            "provider", "real",
        )
        self.store.insert_market_observations(rows)
        outcomes = collect_post_trade_observations(self.store.con, "PO1")
        horizon_5m = next(item for item in outcomes if item["horizon"] == "5m")
        self.assertEqual(horizon_5m["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
