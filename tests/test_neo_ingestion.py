"""Test Phase 3 (ingestion NEO). DB tạm dùng đúng schema Phase 1."""
import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime

from executrace.neo.capture import capture_arrival, capture_evaluation
from executrace.fees import FeeSchedule
from executrace.neo.config import IngestConfig
from executrace.neo.ingest import Ingestor
from executrace.neo.models import RejectedEvent
from executrace.neo.normalizers import normalize_order_event, normalize_snapshot, parse_time
from executrace.neo.runner import consume
from executrace.neo.sources import JsonlReplaySource
from executrace.neo.store import IngestStore

from tests.helpers import Base, order, snap


class TestNormalize(unittest.TestCase):
    def test_time_formats_to_vn_naive(self):
        self.assertEqual(parse_time("2026-11-16T02:00:00Z"), datetime(2026, 11, 16, 9, 0))
        self.assertEqual(parse_time("2026-11-16T09:00:00"), datetime(2026, 11, 16, 9, 0))
        self.assertEqual(parse_time(1794794400000), parse_time(1794794400))  # ms == s

    def test_zero_quote_is_missing_not_price(self):
        s = normalize_snapshot(snap("2026-11-16T09:15:00", bid=0))
        self.assertIsNone(s.bid_price_1)
        self.assertIn("bid_price_1_non_positive_treated_as_missing", s.flags)

    def test_reject_missing_symbol_and_timestamp(self):
        with self.assertRaises(RejectedEvent): normalize_snapshot({"timestamp": "2026-11-16T09:15:00"})
        with self.assertRaises(RejectedEvent): normalize_snapshot({"symbol": "MWG"})

    def test_receive_time_only_when_explicit(self):
        raw = {"symbol": "MWG", "bid_price_1": 1, "ask_price_1": 2}
        with self.assertRaises(RejectedEvent): normalize_snapshot(raw, received_at="2026-11-16T09:15:00")
        s = normalize_snapshot(raw, received_at="2026-11-16T09:15:00", allow_receive_time=True)
        self.assertIn("timestamp_is_receive_time", s.flags)

    def test_invalid_fill_rejected(self):
        with self.assertRaises(RejectedEvent):
            normalize_order_event(order(fill_qty=100, fill_price=0))
        with self.assertRaises(RejectedEvent):
            normalize_order_event(order(oid="", ))

    def test_price_multiplier(self):
        s = normalize_snapshot(snap("2026-11-16T09:15:00", bid=25.0, ask=25.05), price_multiplier=1000)
        self.assertAlmostEqual(s.bid_price_1, 25000)


class TestIngest(Base):
    def test_snapshot_idempotent(self):
        self.assertEqual(self.ing.ingest({"stream": "stock", "payload": snap("2026-11-16T09:15:00")}), "PROCESSED")
        self.assertEqual(self.ing.ingest({"stream": "stock", "payload": snap("2026-11-16T09:15:00")}), "DUPLICATE")
        self.assertEqual(self.count("market_snapshots"), 1)
        self.assertEqual(self.store.con.execute("SELECT source FROM market_snapshots").fetchone()[0], "NEO")

    def test_unlinked_order_pending_then_processed_after_link(self):
        env = {"stream": "trading", "payload": order(fill_qty=400, fill_price=25050, exec_id="E1",
                                                     fill_time="2026-11-16T09:21:00", status="PARTIALLY_FILLED")}
        self.assertEqual(self.ing.ingest(env), "PENDING_LINK")
        self.assertEqual(self.count("child_orders"), 0)
        self.store.link("N1", "PO1")
        self.assertEqual(self.ing.reprocess_pending(), 1)
        self.assertEqual(self.count("child_orders"), 1)
        self.assertEqual(self.count("execution_fills"), 1)

    def test_auto_link_only_when_unique(self):
        ing = Ingestor(self.store, IngestConfig(auto_link=True))
        self.assertEqual(ing.ingest({"stream": "trading", "payload": order()}), "PROCESSED")
        self.store.con.execute("INSERT INTO parent_orders VALUES ('PO2','A1','MWG','BUY',500,25000,"
                               "'2026-11-16T09:10:00',NULL,NULL,NULL,'2026-11-16T14:30:00','OPEN','USER_INPUT')")
        self.store.con.commit()
        self.assertEqual(ing.ingest({"stream": "trading", "payload": order(oid="N2")}), "PENDING_LINK")  # mơ hồ

    def test_fill_dedupe_and_out_of_order_status(self):
        self.store.link("N1", "PO1")
        fill = dict(fill_qty=400, fill_price=25050, exec_id="E1", fill_time="2026-11-16T09:21:00")
        self.ing.ingest({"stream": "trading", "payload": order(status="PARTIALLY_FILLED", ut="2026-11-16T09:21:00", **fill)})
        self.ing.ingest({"stream": "trading", "payload": order(status="PARTIALLY_FILLED", ut="2026-11-16T09:21:00", **fill)})
        self.assertEqual(self.count("execution_fills"), 1)
        # sự kiện cũ đến muộn không được ghi đè trạng thái mới
        self.ing.ingest({"stream": "trading", "payload": order(status="FILLED", ut="2026-11-16T09:30:00")})
        self.ing.ingest({"stream": "trading", "payload": order(status="NEW", ut="2026-11-16T09:20:00")})
        st = self.store.con.execute("SELECT order_status FROM child_orders").fetchone()[0]
        self.assertEqual(st, "FILLED")

    def test_over_target_flagged(self):
        self.store.link("N1", "PO1")
        self.ing.ingest({"stream": "trading", "payload": order(fill_qty=1200, fill_price=25050, exec_id="E9")})
        self.assertTrue(any("vượt target" in f for f in self.ing.flags))

    def test_fee_schedule_used_only_when_payload_has_no_fees(self):
        ing = Ingestor(self.store, IngestConfig(fees=FeeSchedule(commission_rate=0.001)))
        self.store.link("N1", "PO1")
        ing.ingest({"stream": "trading", "payload": order(fill_qty=100, fill_price=25000, exec_id="E2")})
        comm = self.store.con.execute("SELECT commission FROM execution_fills").fetchone()[0]
        self.assertAlmostEqual(comm, 2500.0)

    def test_rejected_goes_to_raw_log(self):
        self.assertEqual(self.ing.ingest({"stream": "stock", "payload": {"symbol": "MWG"}}), "REJECTED")
        r = self.store.con.execute("SELECT status, reason FROM neo_raw_events").fetchone()
        self.assertEqual((r[0], r[1]), ("REJECTED", "missing_or_invalid_timestamp"))


class TestCapture(Base):
    def test_arrival_uses_past_snapshot_never_future(self):
        self.store.link("N1", "PO1")
        self.ing.ingest({"stream": "trading", "payload": order()})  # submit 09:20:00
        self.ing.ingest({"stream": "stock", "payload": snap("2026-11-16T09:19:30", bid=25000, ask=25050)})
        self.ing.ingest({"stream": "stock", "payload": snap("2026-11-16T09:20:10", bid=26000, ask=26050)})  # tương lai
        r = capture_arrival(self.store, "PO1")
        self.assertTrue(r["ok"]); self.assertEqual(r["arrival_price"], 25025)

    def test_arrival_not_substituted_when_stale(self):
        self.store.link("N1", "PO1")
        self.ing.ingest({"stream": "trading", "payload": order()})
        self.ing.ingest({"stream": "stock", "payload": snap("2026-11-16T09:10:00")})  # cũ hơn 60s
        r = capture_arrival(self.store, "PO1")
        self.assertFalse(r["ok"]); self.assertEqual(r["reason"], "snapshot_older_than_tolerance")
        self.assertIsNone(self.store.get_parent("PO1")["arrival_price"])

    def test_evaluation_requires_deadline_passed(self):
        self.ing.ingest({"stream": "stock", "payload": snap("2026-11-16T14:29:50")})
        early = capture_evaluation(self.store, "PO1", now=datetime(2026, 11, 16, 12, 0))
        self.assertEqual(early["reason"], "evaluation_deadline_not_reached")
        late = capture_evaluation(self.store, "PO1", now=datetime(2026, 11, 16, 14, 31))
        self.assertTrue(late["ok"]); self.assertEqual(late["evaluation_price"], 25025)


class TestReplay(Base):
    def test_replay_file(self):
        fp = os.path.join(self.tmp.name, "r.jsonl")
        with open(fp, "w") as fh:
            for env in ({"stream": "stock", "payload": snap("2026-11-16T09:15:00")},
                        {"stream": "stock", "payload": snap("2026-11-16T09:15:01")}):
                fh.write(json.dumps(env) + "\n")
        asyncio.run(consume(JsonlReplaySource(fp), self.ing))
        self.assertEqual(self.count("market_snapshots"), 2)


if __name__ == "__main__":
    unittest.main()
