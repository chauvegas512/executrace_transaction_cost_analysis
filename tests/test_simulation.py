"""Simulator sự kiện: tái lập, không nhìn tương lai, tôn trọng báo giá/giới hạn, phân bổ 6 kịch bản."""
import collections
import json
import unittest

from executrace.data.database import connect
from executrace.simulation.engine import simulate_order
from executrace.simulation.runner import SIM_DAY, plan, run_simulation
from executrace.simulation.scenarios import LOT, SCENARIOS, SCENARIO_BY_KEY
from tests.helpers import TempDB


def fills_key(o):
    return [(f["execution_time"], f["execution_price"], f["execution_qty"]) for f in o.fills]


class TestSimulation(TempDB):
    def test_plan_distributes_100_orders_over_6_scenarios(self):
        p = plan(100)
        c = collections.Counter(sc.key for _, sc, _ in p)
        self.assertEqual(len(c), 6)
        self.assertEqual(sorted(c.values()), [16, 16, 17, 17, 17, 17])
        for sc in SCENARIOS:   # cả BUY lẫn SELL ở mỗi kịch bản
            self.assertEqual({s for _, x, s in p if x.key == sc.key}, {"BUY", "SELL"})

    def test_deterministic_same_seed(self):
        sc = SCENARIO_BY_KEY["rising_market"]
        a, b = simulate_order(sc, 3, 42, "BUY", SIM_DAY), simulate_order(sc, 3, 42, "BUY", SIM_DAY)
        self.assertEqual((a.parent, a.children, a.fills, a.snapshots), (b.parent, b.children, b.fills, b.snapshots))
        c = simulate_order(sc, 3, 43, "BUY", SIM_DAY)
        self.assertNotEqual(fills_key(a), fills_key(c))

    def test_no_lookahead_prefix_invariance(self):
        """Đổi thời hạn đánh giá (tức là 'tương lai' sau mốc ngắn) không được làm đổi bất kỳ fill/snapshot nào trước mốc đó."""
        for key in ("rising_market", "large_order", "low_liquidity"):
            sc = SCENARIO_BY_KEY[key]
            for side in ("BUY", "SELL"):
                short = simulate_order(sc, 5, 7, side, SIM_DAY, deadline_min=40)
                long = simulate_order(sc, 5, 7, side, SIM_DAY, deadline_min=120)
                t_end = short.snapshots[-1]["timestamp"]
                self.assertEqual(fills_key(short), [f for f in fills_key(long) if f[0] <= t_end], f"{key}/{side}")
                self.assertEqual(short.snapshots, long.snapshots[:len(short.snapshots)])
                self.assertEqual(short.parent["decision_price"], long.parent["decision_price"])
                self.assertEqual(short.parent["arrival_price"], long.parent["arrival_price"])

    def test_fills_respect_quotes_limits_and_lots(self):
        run_simulation(24, 42, self.path)
        con = connect(self.path)
        snaps = {(r["symbol"], r["timestamp"]): r for r in con.execute("SELECT * FROM market_snapshots")}
        n = 0
        for f in con.execute("""SELECT f.*, c.limit_price, c.submit_time, c.order_qty, p.side, p.symbol, p.source AS psrc
                                FROM execution_fills f JOIN child_orders c USING (child_order_id)
                                JOIN parent_orders p USING (parent_order_id)"""):
            n += 1
            s = snaps[(f["symbol"], f["execution_time"])]                 # có snapshot đúng thời điểm khớp
            touch = s["ask_price_1"] if f["side"] == "BUY" else s["bid_price_1"]
            self.assertEqual(f["execution_price"], touch)                # khớp tại giá bên đối diện của CHÍNH thời điểm đó
            self.assertLessEqual(f["execution_qty"], 0.5 * (s["ask_volume_1"] if f["side"] == "BUY" else s["bid_volume_1"]))
            if f["side"] == "BUY":
                self.assertLessEqual(f["execution_price"], f["limit_price"])
            else:
                self.assertGreaterEqual(f["execution_price"], f["limit_price"])
            self.assertGreater(f["execution_time"], f["submit_time"])     # độ trễ tối thiểu 1 phút
            self.assertEqual(f["execution_qty"] % LOT, 0)
            self.assertEqual(f["source"], "SIMULATED")
        self.assertGreater(n, 20)
        con.close()

    def test_everything_marked_simulated_and_tca_computed(self):
        out = run_simulation(12, 1, self.path)
        self.assertTrue(all(r["error"] is None for r in out))
        con = connect(self.path)
        for tbl in ("child_orders", "execution_fills", "market_snapshots"):
            self.assertEqual(con.execute(f"SELECT COUNT(*) FROM {tbl} WHERE source!='SIMULATED' AND "
                                         f"{'snapshot_id' if tbl == 'market_snapshots' else 'child_order_id' if tbl == 'child_orders' else 'fill_id'} LIKE 'SIM-%'").fetchone()[0], 0)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM tca_results WHERE parent_order_id LIKE 'SIM-%'").fetchone()[0], 12)
        con.close()

    def test_rerun_is_idempotent_and_keeps_other_data(self):
        con = connect(self.path)
        run_simulation(6, 1, self.path)
        run_simulation(6, 1, self.path)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM parent_orders WHERE parent_order_id LIKE 'SIM-%'").fetchone()[0], 6)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM parent_orders WHERE parent_order_id='PO1'").fetchone()[0], 1)
        con.close()

    def test_scenario_characteristics(self):
        """Đặc trưng định tính của kịch bản (đúng theo thiết kế, tái lập vì seed cố định)."""
        out = run_simulation(60, 42, self.path)
        by = collections.defaultdict(list)
        for r in out:
            by[r["scenario"]].append(r)
        mean = lambda k, f, side=None: sum(r[f] for r in by[k] if side in (None, r["side"])) / len([r for r in by[k] if side in (None, r["side"])])
        self.assertLess(mean("large_order", "fill_rate_pct"), mean("high_liquidity", "fill_rate_pct"))
        self.assertLess(mean("short_deadline", "fill_rate_pct"), 100)
        self.assertGreater(mean("rising_market", "is_bps", "BUY"), mean("falling_market", "is_bps", "BUY"))
        self.assertGreater(mean("falling_market", "is_bps", "SELL"), mean("rising_market", "is_bps", "SELL"))


if __name__ == "__main__":
    unittest.main()
