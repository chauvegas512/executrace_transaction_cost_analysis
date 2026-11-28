"""Cầu nối DB -> engine: kết quả từ DB phải trùng engine gọi trực tiếp; không thay thế dữ liệu thiếu; không nhìn tương lai."""
import json
import unittest

from executrace.analytics.service import TCAUnavailable, compute_order_tca, recalculate
from executrace.data.database import connect
from executrace.data.demo import PID, seed_demo
from executrace.data.simulator import sample_order
from tests.helpers import TempDB

KEYS = ("executed_qty", "unfilled_qty", "fill_rate_pct", "average_execution_price", "delay_cost", "execution_cost",
        "opportunity_cost", "explicit_cost", "implementation_shortfall", "implementation_shortfall_bps",
        "quoted_spread_bps", "effective_spread_bps", "vwap_cost_bps")


class TestService(TempDB):
    def test_demo_in_db_equals_direct_engine_call(self):
        seed_demo(self.path)
        con = connect(self.path)
        from_db = compute_order_tca(con, PID)
        _, direct = sample_order()
        d = direct.to_dict()
        for k in KEYS:
            if d[k] is None:
                self.assertIsNone(from_db[k], k)
            else:
                self.assertAlmostEqual(from_db[k], d[k], places=6, msg=k)
        self.assertEqual(from_db["methodology_version"], "IS-arrival-decomposition-v1.0")
        con.close()

    def test_missing_benchmark_is_not_substituted(self):
        con = connect(self.path)        # PO1 không có arrival/evaluation price
        with self.assertRaises(TCAUnavailable):
            recalculate(con, "PO1")
        self.assertEqual(con.execute("SELECT COUNT(*) FROM tca_results").fetchone()[0], 0)
        con.close()

    def test_future_snapshot_never_used(self):
        seed_demo(self.path)
        con = connect(self.path)
        before = compute_order_tca(con, PID)
        # snapshot rất gần NGAY SAU lần khớp đầu tiên (09:15:00) với giá cực khác: không được ảnh hưởng kết quả
        con.execute("INSERT INTO market_snapshots VALUES ('X1','DEMO01','2026-01-05T09:15:01',1000,1,1010,1,1005,1,1,'SIMULATED')")
        after = compute_order_tca(con, PID)
        for k in KEYS:
            self.assertEqual(before[k], after[k], k)
        con.close()

    def test_trace_lists_source_records(self):
        seed_demo(self.path)
        con = connect(self.path)
        tr = compute_order_tca(con, PID)["trace"]
        self.assertEqual(tr["fills"], ["DEMO-F1", "DEMO-F2", "DEMO-F3"])
        self.assertTrue(all(tr["fill_midpoint_snapshots"].values()))
        self.assertEqual(len(tr["vwap_snapshots"]), 2)
        con.close()

    def test_stale_snapshot_gives_none_and_warning(self):
        seed_demo(self.path)
        con = connect(self.path)
        con.execute("DELETE FROM market_snapshots WHERE snapshot_id IN ('DEMO-S3','DEMO-S4','DEMO-S5')")
        r = compute_order_tca(con, PID)
        self.assertIsNone(r["effective_spread_bps"])
        self.assertTrue(any("không có snapshot" in w for w in r["warnings"]))
        con.close()


if __name__ == "__main__":
    unittest.main()
