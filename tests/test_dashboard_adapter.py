import os
import tempfile
import unittest
from unittest.mock import patch

from executrace.dashboard.adapter import load_parents
from executrace.data.database import connect


class TestDashboardAdapter(unittest.TestCase):
    def test_load_parents_marks_orders_with_saved_tca(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "dashboard.db")
            con = connect(db_path)
            con.executemany(
                """INSERT INTO parent_orders
                   (parent_order_id, symbol, side, target_qty, decision_price, decision_time, source)
                   VALUES (?, 'MWG', 'BUY', 100, 25000, ?, 'USER_INPUT')""",
                [("PO-OLDER", "2026-11-28T09:15:00"),
                 ("PO-LATEST", "2026-11-28T09:20:00")],
            )
            con.execute(
                "INSERT INTO tca_results VALUES (?, ?, ?, ?)",
                ("PO-OLDER", "test", "{}", "2026-11-28T09:30:00"),
            )
            con.execute(
                """INSERT INTO child_orders
                   (child_order_id, parent_order_id, order_qty, source)
                   VALUES ('CO-OLDER', 'PO-OLDER', 100, 'NEO')"""
            )
            con.execute(
                """INSERT INTO execution_fills
                   (fill_id, child_order_id, execution_time, execution_price, execution_qty, source)
                   VALUES ('FILL-OLDER', 'CO-OLDER', '2026-11-28T09:25:00', 25000, 50, 'NEO')"""
            )
            con.commit()
            con.close()

            with patch.dict(os.environ, {"EXECUTRACE_DB": db_path}):
                parents = load_parents()

        self.assertEqual(list(parents["parent_order_id"]), ["PO-LATEST", "PO-OLDER"])
        self.assertEqual(list(parents["has_tca_result"]), [0, 1])
        self.assertEqual(list(parents["neo_fill_count"]), [0, 1])


if __name__ == "__main__":
    unittest.main()
