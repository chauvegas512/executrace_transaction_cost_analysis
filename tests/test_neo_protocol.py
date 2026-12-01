"""Test giao thức NEO + ánh xạ field theo tài liệu NEO OpenAPI 6.1-6.3.
Các message mẫu dựng từ tên field trong tài liệu (giá trị là giả lập), KHÔNG phải dữ liệu thật."""
import unittest

from executrace.neo.config import neo_ingest_config
from executrace.neo.ingest import Ingestor
from executrace.neo.protocol import (SeqTracker, build_heartbeat, build_subscribe, build_trading_auth,
                                     classify_stock_message, classify_trading_message)
from tests.helpers import Base

STOCK_HPG = {"symbol": "HPG", "ceilingPrice": 31900, "floorPrice": 27800, "refPrice": 29850,
             "bidPrice1": "29750.0", "bidVol1": 293000, "askPrice1": "29800.0", "askVol1": 4000,
             "closePrice": 29800, "closeVol": 200, "totalTradingVolume": 5736600,
             "totalTradingValue": 171836675000}


def order_msg(stream_id, seq, **data):
    d = {"messageType": "order", "market": "equity", "orderId": "0001090226013174", "custodyId": "116C078034",
         "accountId": "0001719983", "symbol": "MWG", "price": "25,050", "side": "buy", "qty": "1000",
         "type": "limit", "priceType": "LO", "orderStatus": "PS", "remainQty": "1000", "cancelQty": None,
         "lastPrice": None, "lastQty": None, "txTime": None, "modifiedDate": None,
         "createdAt": "2026-11-16T02:20:00.000+00:00", "feeRate": 0.0, "taxRate": 0.0}
    d.update(data)
    return {"streamId": stream_id, "seq": seq, "type": "order_status", "data": d}


class TestSeqTracker(unittest.TestCase):
    def test_baseline_from_first_message_no_history_request(self):
        t = SeqTracker(); t.observe(58)
        self.assertEqual((t.last_synced, t.max_received, t.missing()), (58, 58, []))

    def test_gap_then_filled(self):
        t = SeqTracker()
        for s in (1, 2, 5, 6):
            t.observe(s)
        self.assertEqual((t.last_synced, t.missing(), t.max_received), (2, [3, 4], 6))
        t.observe(3); t.observe(4)
        self.assertEqual((t.last_synced, t.missing()), (6, []))

    def test_duplicates_and_garbage_ignored(self):
        t = SeqTracker()
        for s in (1, 1, None, "x", True, -3, 2):
            t.observe(s)
        self.assertEqual(t.last_synced, 2)

    def test_missing_capped_at_500(self):
        t = SeqTracker(); t.observe(1); t.observe(5000)
        self.assertEqual(len(t.missing()), 500)


class TestMessages(unittest.TestCase):
    def test_builders(self):
        t = SeqTracker()
        self.assertEqual(build_trading_auth("TOK", t), {"action": "auth", "data": {"token": "TOK"}})
        self.assertEqual(build_trading_auth("TOK", t, "string"), {"action": "auth", "data": "TOK"})
        for s in (1, 2, 5):
            t.observe(s)
        self.assertEqual(build_trading_auth("TOK", t)["data"],
                         {"token": "TOK", "lastSyncedSeq": 2, "missingSeqs": [3, 4]})
        self.assertEqual(build_heartbeat(t)["data"], {"lastSyncedSeq": 2, "missingSeqs": [3, 4], "maxReceivedSeq": 5})
        self.assertEqual(build_subscribe("stockInfo", ["vpb", "hpg"]),
                         {"type": "sub", "channel": "stockInfo", "listId": ["VPB", "HPG"]})

    def test_only_order_status_and_stockinfo_pass(self):
        for typ in ("smart_otp_notification", "account_notification", "cash_notification",
                    "signal_sync_se", "der_transaction"):
            kind, data, _ = classify_trading_message({"type": typ, "seq": 3, "data": {"otpCode": "123456"}})
            self.assertEqual((kind, data), ("other", None))
        self.assertEqual(classify_trading_message(order_msg("1-0", 1))[0], "order")
        self.assertEqual(classify_stock_message({"symbol": "VPB", "indexCode": None})[0], "other")
        self.assertEqual(classify_stock_message({"indexCode": "VN30", "indexValue": "1"})[0], "other")
        self.assertEqual(classify_stock_message(STOCK_HPG)[0], "stockInfo")
        self.assertEqual(classify_stock_message({"channel": "stockInfo", "data": STOCK_HPG})[0], "stockInfo")


class TestNeoMapping(Base):
    def setUp(self):
        super().setUp()
        self.ing = Ingestor(self.store, neo_ingest_config())

    def test_stockinfo_mapped_with_receive_time(self):
        st = self.ing.ingest({"stream": "stock", "received_at": "2026-11-16T10:00:00.123", "payload": STOCK_HPG})
        self.assertEqual(st, "PROCESSED")
        r = self.store.con.execute("SELECT * FROM market_snapshots").fetchone()
        self.assertEqual((r["bid_price_1"], r["ask_price_1"], r["last_price"], r["source"]),
                         (29750.0, 29800.0, 29800.0, "NEO"))
        self.assertEqual(r["timestamp"], "2026-11-16T10:00:00.123000")
        observation = self.store.con.execute("SELECT * FROM market_observations").fetchone()
        self.assertIsNone(observation["data_timestamp"])
        self.assertEqual(observation["data_quality_status"], "receive_time_only")
        self.assertIsNone(observation["bid_price"])
        self.assertIsNone(observation["ask_price"])

    def test_order_flow_fill_dedupe_by_streamid_and_vn_time(self):
        self.store.link("0001090226013174", "PO1")
        e1 = order_msg("1700-0", 1, orderStatus="PS")
        e2 = order_msg("1701-0", 2, orderStatus="PM", lastPrice="25,050", lastQty="400", remainQty="600",
                       txTime="2026-11-16T09:21:00")
        for e in (e1, e2, e2):   # e2 lặp lại như khi server replay
            self.ing.ingest({"stream": "trading", "received_at": "2026-11-16T09:21:01", "payload": e["data"],
                             "meta": {"streamId": e["streamId"], "seq": e["seq"]}})
        c = self.store.con.execute("SELECT * FROM child_orders").fetchone()
        self.assertEqual((c["order_qty"], c["limit_price"], c["submit_time"]),
                         (1000.0, 25050.0, "2026-11-16T09:20:00.000000"))  # 02:20Z -> 09:20 giờ VN
        f = self.store.con.execute("SELECT * FROM execution_fills").fetchall()
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["fill_id"], f[0]["execution_qty"], f[0]["execution_price"]), ("NEO-1701-0", 400.0, 25050.0))
        self.assertEqual(self.ing.flags, [])   # qty - remainQty = 400 = fill đã lưu

    def test_derivatives_ignored_not_stored(self):
        e = order_msg("9-0", 9, market="derivatives", symbol="41I1G8000")
        st = self.ing.ingest({"stream": "trading", "received_at": "2026-11-16T09:21:01",
                              "payload": e["data"], "meta": {"streamId": "9-0"}})
        self.assertEqual(st, "IGNORED")
        self.assertEqual((self.count("child_orders"), self.count("neo_raw_events")), (0, 0))

    def test_remainqty_mismatch_flagged(self):
        self.store.link("0001090226013174", "PO1")
        e = order_msg("1-0", 1, lastPrice="25050", lastQty="400", remainQty="300", txTime="2026-11-16T09:21:00")
        self.ing.ingest({"stream": "trading", "payload": e["data"], "meta": {"streamId": "1-0"},
                         "received_at": "2026-11-16T09:21:01"})
        self.assertTrue(any("khác qty-remainQty-cancelQty" in f for f in self.ing.flags))

    def test_sensitive_ids_not_required_fields(self):
        # account_id của NEO không được dùng để lọc auto-link (accountId NEO != account_id nhập ở parent)
        ing = Ingestor(self.store, neo_ingest_config(auto_link=True))
        e = order_msg("2-0", 2)
        self.assertEqual(ing.ingest({"stream": "trading", "payload": e["data"], "meta": {"streamId": "2-0"},
                                     "received_at": "2026-11-16T09:20:05"}), "PROCESSED")


if __name__ == "__main__":
    unittest.main()
