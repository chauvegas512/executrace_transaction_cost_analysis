"""Lệnh mẫu có sẵn (số liệu y hệt data/simulator.py) để xem dashboard ngay. Mọi bản ghi source = SIMULATED."""
from __future__ import annotations

from ..analytics.service import recalculate
from ..data.database import connect

PID = "PO-DEMO-001"
DAY = "2026-01-05"
# (giờ, bid, ask, KL luỹ kế, giá trị luỹ kế): khoảng 09:10 -> 09:24:50 có VWAP đúng 27.090
_V0 = 100_000
SNAPS = [("09:00:00", 26975, 27025, 0, 0.0),
         ("09:10:00", 27050, 27100, _V0, _V0 * 27_000.0),
         ("09:14:50", 27030, 27080, _V0 + 30_000, _V0 * 27_000.0 + 30_000 * 27_090.0),
         ("09:19:50", 27050, 27100, _V0 + 60_000, _V0 * 27_000.0 + 60_000 * 27_090.0),
         ("09:24:50", 27070, 27120, _V0 + 90_000, _V0 * 27_000.0 + 90_000 * 27_090.0),
         ("14:29:50", 27175, 27225, _V0 + 400_000, _V0 * 27_000.0 + 400_000 * 27_100.0)]
FILLS = [(27080, 2000, 20000, "09:15:00"), (27100, 2500, 25000, "09:20:00"), (27120, 2000, 20000, "09:25:00")]


def seed_demo(db=None) -> dict:
    con = connect(db)
    t = lambda hms: f"{DAY}T{hms}"
    try:
        with con:
            for sql in ("DELETE FROM tca_results WHERE parent_order_id=?",
                        "DELETE FROM execution_fills WHERE fill_id LIKE 'DEMO-%'",
                        "DELETE FROM child_orders WHERE parent_order_id=?",
                        "DELETE FROM market_snapshots WHERE snapshot_id LIKE 'DEMO-%'",
                        "DELETE FROM parent_orders WHERE parent_order_id=?"):
                con.execute(sql, (PID,) if "?" in sql else ())
            con.execute("""INSERT INTO parent_orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (PID, "DEMO", "DEMO01", "BUY", 10_000, 27_000, t("09:00:00"), 27_050, t("09:10:00"),
                         27_200, t("14:30:00"), "PARTIAL", "SIMULATED"))
            con.execute("INSERT INTO child_orders VALUES (?,?,?,?,?,?,?,?,?,?)",
                        ("DEMO-CO-1", PID, None, "LO", 10_000, 27_120, t("09:10:00"), t("09:25:00"),
                         "CANCELLED", "SIMULATED"))
            for i, (px, q, fee, hms) in enumerate(FILLS, 1):
                con.execute("INSERT INTO execution_fills VALUES (?,?,?,?,?,?,?,?,?)",
                            (f"DEMO-F{i}", "DEMO-CO-1", t(hms), px, q, fee, 0, 0, "SIMULATED"))
            for i, (hms, bid, ask, vol, val) in enumerate(SNAPS, 1):
                con.execute("INSERT INTO market_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (f"DEMO-S{i}", "DEMO01", t(hms), bid, 10_000, ask, 10_000, (bid + ask) / 2, vol, val, "SIMULATED"))
        return recalculate(con, PID)
    finally:
        con.close()
