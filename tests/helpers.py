"""Tiện ích dùng chung cho test: DB tạm dùng ĐÚNG schema Phase 1 (initialize_database)."""
import os
import tempfile
import unittest

from executrace.data.database import connect
from executrace.neo.store import IngestStore


def snap(ts, bid=25000, ask=25050, sym="MWG", **kw):
    return {"symbol": sym, "timestamp": ts, "bid_price_1": bid, "ask_price_1": ask,
            "bid_volume_1": 100, "ask_volume_1": 200, "last_price": 25000,
            "total_volume": 1000, "total_value": 25_000_000, **kw}


def order(oid="N1", status="NEW", ut="2026-11-16T09:20:00", **kw):
    return {"neo_order_id": oid, "symbol": "MWG", "side": "BUY", "order_type": "LO", "order_qty": 1000,
            "limit_price": 25050, "submit_time": "2026-11-16T09:20:00", "update_time": ut, "status": status, **kw}


class TempDB(unittest.TestCase):
    """DB tạm với schema thật + 1 parent order 'PO1' (BUY 1000 MWG)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "t.db")
        con = connect(self.path)
        con.execute("INSERT INTO parent_orders VALUES ('PO1','A1','MWG','BUY',1000,25000,'2026-11-16T09:15:00',"
                    "NULL,NULL,NULL,'2026-11-16T14:30:00','OPEN','USER_INPUT')")
        con.commit(); con.close()

    def tearDown(self):
        self.tmp.cleanup()


class Base(TempDB):
    def setUp(self):
        super().setUp()
        self.store = IngestStore(self.path)
        from executrace.neo.ingest import Ingestor
        self.ing = Ingestor(self.store)

    def tearDown(self):
        self.store.close()
        super().tearDown()

    def count(self, table):
        return self.store.con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
