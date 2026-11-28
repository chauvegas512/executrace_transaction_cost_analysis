"""Kiểm định Phase 4: công thức, tính lại độc lập, phát hiện lỗi dữ liệu, kiểm định dữ liệu NEO thật, báo cáo."""
import csv
import json
import os
import tempfile
import unittest

from executrace.analytics.service import recalculate
from executrace.data.database import connect
from executrace.data.demo import PID, seed_demo
from executrace.simulation.runner import run_simulation
from executrace.validation import checks, formula_cases, independent, real_data
from executrace.validation.report import build_report
from tests.helpers import Base, TempDB, order


class TestFormulaCases(unittest.TestCase):
    def test_all_spec_and_property_cases_pass(self):
        res = formula_cases.run_all()
        self.assertEqual(len([c for c in res if c.group == "Spec §7"]), 8)
        failed = [(c.name, c.detail) for c in res if not c.passed]
        self.assertEqual(failed, [])
        self.assertGreaterEqual(len(res), 17)

    def test_formula_cases_detect_a_broken_engine(self):
        """Kiểm định phải BẮT được lỗi: thay engine bằng bản sai dấu thì có ca FAIL."""
        from executrace.analytics import tca
        orig = tca._sign
        tca._sign = lambda side: -orig(side)
        try:
            res = formula_cases.spec_cases()
        finally:
            tca._sign = orig
        self.assertTrue(any(not c.passed for c in res))


class TestIndependent(TempDB):
    def test_independent_matches_on_simulation_and_demo(self):
        run_simulation(30, 42, self.path)
        seed_demo(self.path)
        con = connect(self.path)
        v = independent.verify_all(con)
        self.assertEqual(v["checked"], 31)
        self.assertEqual((v["mismatched"], v["errors"]), ([], []))
        con.close()

    def test_independent_detects_tampered_result(self):
        seed_demo(self.path)
        con = connect(self.path)
        j = json.loads(con.execute("SELECT result_json FROM tca_results").fetchone()[0])
        j["implementation_shortfall"] += 1000
        con.execute("UPDATE tca_results SET result_json=?", (json.dumps(j),))
        v = independent.verify_all(con)
        self.assertEqual(len(v["mismatched"]), 1)
        self.assertEqual(v["mismatched"][0]["diffs"][0]["metric"], "implementation_shortfall")
        con.close()


class TestChecks(TempDB):
    def codes(self, con):
        return {i["code"] for i in checks.run_checks(con)["issues"]}

    def test_clean_data_has_no_issues(self):
        run_simulation(18, 42, self.path)
        con = connect(self.path)
        r = checks.run_checks(con)
        self.assertEqual([i for i in r["issues"] if i["severity"] == "ERROR"], [])
        self.assertEqual(r["missing_snapshot_rate"], 0.0)
        con.close()

    def test_detects_injected_problems(self):
        seed_demo(self.path)
        con = connect(self.path)
        # quá target, fill trước khi gửi, vượt giá giới hạn, trùng lặp, lẫn nguồn, offset múi giờ, snapshot tương lai
        con.execute("INSERT INTO execution_fills VALUES ('DEMO-F9','DEMO-CO-1','2026-01-05T09:05:00',27500,9000,0,0,0,'NEO')")
        con.execute("INSERT INTO execution_fills VALUES ('DEMO-F10','DEMO-CO-1','2026-01-05T09:20:00',27100,2500,25000,0,0,'SIMULATED')")
        con.execute("UPDATE parent_orders SET decision_time='2026-01-05T09:00:00+07:00'")
        got = self.codes(con)
        for c in ("C02_fills_exceed_target", "C04_fill_before_submit", "C06_limit_violation", "C07_duplicate_fill",
                  "C09_provenance_mix", "C08_timestamp_format", "C10_child_overfill"):
            self.assertIn(c, got)
        con.close()

    def test_future_snapshot_in_trace_is_error(self):
        seed_demo(self.path)
        con = connect(self.path)
        j = json.loads(con.execute("SELECT result_json FROM tca_results").fetchone()[0])
        j["trace"]["fill_midpoint_snapshots"]["DEMO-F1"] = "DEMO-S6"   # snapshot 14:29:50 > giờ khớp 09:15
        con.execute("UPDATE tca_results SET result_json=?", (json.dumps(j),))
        self.assertIn("C15_future_snapshot", self.codes(con))
        con.close()

    def test_missing_snapshot_rate_reported(self):
        seed_demo(self.path)
        con = connect(self.path)
        con.execute("DELETE FROM market_snapshots WHERE snapshot_id IN ('DEMO-S3','DEMO-S4')")
        r = checks.run_checks(con)
        self.assertAlmostEqual(r["missing_snapshot_rate"], 2 / 3)
        self.assertIn("C13_missing_snapshot_rate", {i["code"] for i in r["issues"]})
        con.close()


class TestRealData(Base):
    def test_no_neo_data_is_reported_not_faked(self):
        seed_demo(self.path)
        con = connect(self.path)
        r = real_data.run_real_validation(con)
        self.assertEqual(r["status"], "NO_DATA")
        con.close()

    def test_stream_vs_fills_reconciliation(self):
        # dựng một lệnh NEO thật qua pipeline (payload theo tên field NEO) rồi đối chiếu
        from executrace.neo.config import neo_ingest_config
        from executrace.neo.ingest import Ingestor
        ing = Ingestor(self.store, neo_ingest_config())
        self.store.link("77", "PO1")

        def msg(sid, seq, last_qty, remain, ut):
            d = {"market": "equity", "orderId": "77", "symbol": "MWG", "price": "25,050", "side": "buy", "qty": "1000",
                 "priceType": "LO", "orderStatus": "PM", "remainQty": str(remain), "lastQty": last_qty,
                 "lastPrice": "25,050" if last_qty else None, "txTime": ut, "createdAt": "2026-11-16T02:20:00.000+00:00"}
            ing.ingest({"stream": "trading", "received_at": ut, "payload": d, "meta": {"streamId": sid, "seq": seq}})

        msg("A", 1, "400", 600, "2026-11-16T09:21:00")
        msg("B", 2, "100", 500, "2026-11-16T09:22:00")
        msg("B", 2, "100", 500, "2026-11-16T09:22:00")           # replay trùng
        con = connect(self.path)
        r = real_data.run_real_validation(con)
        self.assertEqual(r["status"], "OK")
        self.assertEqual(r["stream_vs_fills"]["mismatches"], 0)
        self.assertEqual(r["event_integrity"]["duplicate_stream_ids"], 1)      # ghi nhận nhưng đã chống trùng
        self.assertEqual(con.execute("SELECT COUNT(*) FROM execution_fills WHERE source='NEO'").fetchone()[0], 2)
        # làm hỏng dữ liệu: xoá một fill -> phải phát hiện lệch
        con.execute("DELETE FROM execution_fills WHERE fill_id='NEO-B'")
        con.commit()
        r2 = real_data.run_real_validation(con)
        self.assertEqual(r2["status"], "ISSUES")
        self.assertEqual(r2["stream_vs_fills"]["rows"][0]["result"], "MISMATCH")
        con.close()

    def test_orderbook_csv_reconciliation(self):
        from executrace.neo.config import neo_ingest_config
        from executrace.neo.ingest import Ingestor
        ing = Ingestor(self.store, neo_ingest_config())
        self.store.link("88", "PO1")
        d = {"market": "equity", "orderId": "88", "symbol": "MWG", "price": "25,000", "side": "buy", "qty": "500",
             "priceType": "LO", "orderStatus": "M", "remainQty": "300", "lastQty": "200", "lastPrice": "25,000",
             "txTime": "2026-11-16T09:21:00", "createdAt": "2026-11-16T02:20:00.000+00:00"}
        ing.ingest({"stream": "trading", "received_at": "2026-11-16T09:21:00", "payload": d, "meta": {"streamId": "Z", "seq": 1}})
        con = connect(self.path)
        for qty, expect in ((200, 0), (300, 1)):
            f = os.path.join(self.tmp.name, f"ob{qty}.csv")
            with open(f, "w", newline="") as fh:
                w = csv.writer(fh); w.writerow(["orderId", "execQty", "execPrice"]); w.writerow(["88", qty, 25000])
            self.assertEqual(real_data.reconcile_orderbook_csv(con, f)["mismatches"], expect)
        con.close()


class TestReport(TempDB):
    def test_report_files_and_verdict(self):
        run_simulation(36, 42, self.path)
        seed_demo(self.path)
        out = tempfile.mkdtemp()
        s = build_report(self.path, out_dir=out)
        self.assertTrue(s["ok"], s["failures"])
        for f in ("validation_report.md", "validation_summary.json", "simulation_orders.csv"):
            self.assertTrue(os.path.exists(os.path.join(out, f)), f)
        with open(os.path.join(out, "validation_report.md"), encoding="utf-8") as fh:
            md = fh.read()
        for h in ("Kiểm định công thức", "Mô phỏng theo sự kiện", "Tính lại độc lập", "Dữ liệu NEO thật", "truy vết"):
            self.assertIn(h, md)
        self.assertEqual(s["real_data"]["status"], "NO_DATA")

    def test_report_fails_when_data_is_corrupted(self):
        run_simulation(12, 42, self.path)
        con = connect(self.path)
        con.execute("UPDATE execution_fills SET execution_qty = execution_qty * 1000 WHERE fill_id='SIM-001-F1'")
        con.commit(); con.close()
        s = build_report(self.path, out_dir=tempfile.mkdtemp())
        self.assertFalse(s["ok"])


if __name__ == "__main__":
    unittest.main()
