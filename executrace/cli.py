"""Một cửa duy nhất cho mọi phase:  python -m executrace <lệnh>   (hoặc  run <lệnh>  trên Windows)

  all         Chạy tất cả: dữ liệu mẫu -> mô phỏng 100 lệnh -> kiểm định -> test      (Phase 1-4)
  demo        Tạo DB + lệnh mẫu                                                         (Phase 1)
  dashboard   Mở dashboard Streamlit                                                    (Phase 2)
  neo ...     Kết nối NEO: check-login | record | live | replay | link | finalize      (Phase 3)
  simulate    Mô phỏng theo sự kiện (mặc định 100 lệnh, 6 kịch bản)                    (Phase 4)
  validate    Kiểm định + ghi reports/validation_report.md                               (Phase 4)
  test        Chạy toàn bộ unit test (pytest)
  status      Xem DB đang có gì và kết quả kiểm định gần nhất
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import config


def _utf8() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass


def cmd_demo(a=None) -> int:
    from .data.demo import seed_demo
    r = seed_demo()
    print(f"[demo] Đã nạp lệnh mẫu PO-DEMO-001 vào {config.get_db_path()}")
    print(f"       IS = {r['implementation_shortfall']:,.0f} VND ({r['implementation_shortfall_bps']:.2f} bps), "
          f"fill rate {r['fill_rate_pct']:.1f}%")
    return 0


def cmd_simulate(a) -> int:
    from .simulation.runner import run_simulation
    from .simulation.scenarios import SCENARIOS
    keys = a.scenarios.split(",") if getattr(a, "scenarios", None) else None
    step = max(1, a.n // 10)
    summary = run_simulation(a.n, a.seed, scenario_keys=keys,
                             progress=lambda i, n: print(f"[simulate] {i}/{n}", end="\r") if i % step == 0 or i == n else None)
    bad = [r for r in summary if r["error"]]
    print(f"[simulate] Đã mô phỏng {len(summary)} lệnh (seed={a.seed}), tính TCA lỗi: {len(bad)}          ")
    for sc in SCENARIOS:
        rows = [r for r in summary if r["scenario"] == sc.key]
        if rows and not keys or rows and sc.key in (keys or []):
            ok = [r for r in rows if r["is_bps"] is not None]
            if ok:
                print(f"           {sc.title:<44} n={len(rows):>3}  IS TB {sum(r['is_bps'] for r in ok)/len(ok):7.1f} bps  "
                      f"fill TB {sum(r['fill_rate_pct'] for r in ok)/len(ok):5.1f}%")
    return 1 if bad else 0


def cmd_validate(a) -> int:
    from .data.database import connect
    from .validation.report import build_report
    if a.trace:
        con = connect()
        row = con.execute("SELECT result_json FROM tca_results WHERE parent_order_id=?", (a.trace,)).fetchone()
        con.close()
        if not row:
            print(f"Không có kết quả TCA cho {a.trace}")
            return 1
        print(json.dumps(json.loads(row[0]).get("trace"), ensure_ascii=False, indent=2))
        return 0
    s = build_report(orderbook_csv=a.orderbook)
    f = s["formula"]
    print(f"[validate] Công thức      : {f['passed']}/{f['total']} đạt")
    i = s["independent"]
    print(f"[validate] Tính lại độc lập: {i['matched']}/{i['checked']} lệnh khớp")
    d = s["data_quality"]
    print(f"[validate] Chất lượng dữ liệu: {d['errors']} lỗi, {d['warnings']} cảnh báo")
    print(f"[validate] Dữ liệu NEO thật: {s['real_data']['status']}")
    for c in s["simulation"]["directional_checks"]:
        print(f"           {c['result']:<5} {c['check']} – {c['detail']}")
    print(f"[validate] KẾT LUẬN: {'ĐẠT' if s['ok'] else 'CHƯA ĐẠT'}" + ("" if s["ok"] else " – " + "; ".join(s["failures"])))
    print(f"           Báo cáo: {s['files']['report']}")
    return 0 if s["ok"] else 1


def cmd_test(a=None) -> int:
    env = dict(os.environ, PYTHONPATH=str(config.ROOT))
    print("[test] pytest -q ...")
    return subprocess.call([sys.executable, "-m", "pytest", "-q"], cwd=config.ROOT, env=env)


def cmd_dashboard(a) -> int:
    from .data.database import initialize_database
    initialize_database()
    app = Path(__file__).parent / "dashboard" / "app.py"
    env = dict(os.environ, PYTHONPATH=str(config.ROOT), EXECUTRACE_DB=config.get_db_path())
    print(f"[dashboard] DB: {config.get_db_path()}  –  mở trình duyệt tại http://localhost:{a.port}")
    return subprocess.call([sys.executable, "-m", "streamlit", "run", str(app), "--server.port", str(a.port)], env=env)


def cmd_neo(a) -> int:
    from .neo.runner import main as neo_main
    neo_main(a.neo_args)
    return 0


def cmd_status(a=None) -> int:
    from .data.database import connect
    con = connect()
    print(f"DB: {config.get_db_path()}")
    for tbl in ("parent_orders", "child_orders", "execution_fills", "market_snapshots", "tca_results"):
        by = {r[0]: r[1] for r in con.execute(f"SELECT {'source' if tbl != 'tca_results' else chr(39) + 'all' + chr(39)}, COUNT(*) FROM {tbl} GROUP BY 1")}
        print(f"  {tbl:<18} {by if by else '(trống)'}")
    con.close()
    p = config.get_report_dir() / "validation_summary.json"
    if p.exists():
        s = json.loads(p.read_text(encoding="utf-8"))
        print(f"Kiểm định gần nhất ({s['generated_at']}): {'ĐẠT' if s['ok'] else 'CHƯA ĐẠT'}")
    else:
        print("Chưa chạy kiểm định (run validate).")
    return 0


def cmd_all(a) -> int:
    steps = [("Dữ liệu mẫu (Phase 1)", lambda: cmd_demo()),
             (f"Mô phỏng {a.n} lệnh (Phase 4)", lambda: cmd_simulate(argparse.Namespace(n=a.n, seed=a.seed, scenarios=None))),
             ("Kiểm định (Phase 4)", lambda: cmd_validate(argparse.Namespace(trace=None, orderbook=None)))]
    if not a.no_tests:
        steps.append(("Unit test", cmd_test))
    results = []
    for name, fn in steps:
        print(f"\n=== {name} ===")
        results.append((name, fn()))
    print("\n=== TỔNG KẾT ===")
    for name, rc in results:
        print(f"  {'OK  ' if rc == 0 else 'LỖI '} {name}")
    print("\nXem kết quả: reports\\validation_report.md   |   Mở dashboard: run dashboard")
    return 0 if all(rc == 0 for _, rc in results) else 1


def main(argv=None) -> None:
    _utf8()
    ap = argparse.ArgumentParser(prog="run", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("all"); p.add_argument("--n", type=int, default=100); p.add_argument("--seed", type=int, default=42)
    p.add_argument("--no-tests", action="store_true"); p.set_defaults(fn=cmd_all)
    sub.add_parser("demo").set_defaults(fn=cmd_demo)
    p = sub.add_parser("simulate"); p.add_argument("--n", type=int, default=100); p.add_argument("--seed", type=int, default=42)
    p.add_argument("--scenarios", help="vd: rising_market,falling_market"); p.set_defaults(fn=cmd_simulate)
    p = sub.add_parser("validate"); p.add_argument("--trace", metavar="PARENT_ORDER_ID")
    p.add_argument("--orderbook", metavar="CSV", help="export /trading/orderBook để đối chiếu"); p.set_defaults(fn=cmd_validate)
    sub.add_parser("test").set_defaults(fn=cmd_test)
    p = sub.add_parser("dashboard"); p.add_argument("--port", type=int, default=8501); p.set_defaults(fn=cmd_dashboard)
    p = sub.add_parser("neo"); p.add_argument("neo_args", nargs=argparse.REMAINDER); p.set_defaults(fn=cmd_neo)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    a = ap.parse_args(argv)
    sys.exit(a.fn(a))
