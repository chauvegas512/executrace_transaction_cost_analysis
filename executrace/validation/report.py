"""Chạy toàn bộ kiểm định Phase 4 và ghi báo cáo vào reports/:
  validation_report.md, validation_summary.json, simulation_orders.csv"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd

from ..analytics import METHODOLOGY_VERSION
from ..config import get_report_dir
from ..data.database import connect
from . import checks, formula_cases, independent, real_data


def _has(con, table):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def load_sim_frame(con: sqlite3.Connection) -> pd.DataFrame:
    if not _has(con, "sim_orders"):
        return pd.DataFrame()
    rows = con.execute("""SELECT p.parent_order_id, p.side, p.symbol, p.target_qty, p.decision_price, p.status,
                                 s.scenario, t.result_json
                          FROM parent_orders p JOIN sim_orders s USING (parent_order_id)
                          LEFT JOIN tca_results t USING (parent_order_id) ORDER BY p.parent_order_id""").fetchall()
    recs = []
    for r in rows:
        d = {k: r[k] for k in ("parent_order_id", "side", "symbol", "target_qty", "decision_price", "status", "scenario")}
        j = json.loads(r["result_json"]) if r["result_json"] else None
        d["has_result"] = j is not None
        if j:
            notional = r["target_qty"] * r["decision_price"]
            d.update(is_bps=j["implementation_shortfall_bps"], is_vnd=j["implementation_shortfall"],
                     fill_rate_pct=j["fill_rate_pct"], executed_qty=j["executed_qty"],
                     quoted_spread_bps=j["quoted_spread_bps"], effective_spread_bps=j["effective_spread_bps"],
                     vwap_cost_bps=j["vwap_cost_bps"], opportunity_cost=j["opportunity_cost"],
                     avg_price=j["average_execution_price"])
            for k in ("delay", "execution", "opportunity", "explicit"):
                d[f"{k}_bps"] = j[f"{k}_cost"] / notional * 1e4
        recs.append(d)
    return pd.DataFrame(recs)


def scenario_table(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty or "is_bps" not in df:
        return pd.DataFrame()
    g = df[df.has_result].groupby("scenario", sort=False)
    t = g.agg(n=("parent_order_id", "count"), n_buy=("side", lambda s: (s == "BUY").sum()),
              is_bps_mean=("is_bps", "mean"), is_bps_median=("is_bps", "median"),
              fill_rate_mean=("fill_rate_pct", "mean"), quoted_spread_bps=("quoted_spread_bps", "mean"),
              effective_spread_bps=("effective_spread_bps", "mean"), delay_bps=("delay_bps", "mean"),
              execution_bps=("execution_bps", "mean"), opportunity_bps=("opportunity_bps", "mean"),
              explicit_bps=("explicit_bps", "mean")).reset_index()
    t["n_sell"] = t["n"] - t["n_buy"]
    return t


def directional_checks(df: pd.DataFrame) -> list[dict]:
    """Kiểm tra hợp lý theo KỲ VỌNG (không phải kiểm định thống kê; mẫu nhỏ). Nhóm < 3 lệnh thì bỏ qua."""
    out = []
    if df.empty or "is_bps" not in df:
        return out
    d = df[df.has_result]

    def m(sc, col, side=None):
        x = d[(d.scenario == sc) & ((d.side == side) if side else True)][col].dropna()
        return (x.mean(), len(x)) if len(x) >= 3 else (None, len(x))

    def add(name, a, b, op, label):
        (va, na), (vb, nb) = a, b
        if va is None or vb is None:
            out.append({"check": name, "result": "SKIP", "detail": f"mẫu quá nhỏ (n={na},{nb})"})
            return
        ok = va > vb if op == ">" else va < vb
        out.append({"check": name, "result": "PASS" if ok else "FAIL", "detail": f"{label}: {va:.2f} {op} {vb:.2f} (n={na},{nb})"})

    add("Thị trường tăng: BUY tốn kém hơn SELL", m("rising_market", "is_bps", "BUY"), m("rising_market", "is_bps", "SELL"), ">", "IS bps")
    add("Thị trường giảm: SELL tốn kém hơn BUY", m("falling_market", "is_bps", "SELL"), m("falling_market", "is_bps", "BUY"), ">", "IS bps")
    add("BUY: thị trường tăng tốn kém hơn giảm", m("rising_market", "is_bps", "BUY"), m("falling_market", "is_bps", "BUY"), ">", "IS bps")
    add("Thanh khoản thấp có spread niêm yết rộng hơn", m("low_liquidity", "quoted_spread_bps"), m("high_liquidity", "quoted_spread_bps"), ">", "quoted spread bps")
    add("Thanh khoản thấp có effective spread cao hơn", m("low_liquidity", "effective_spread_bps"), m("high_liquidity", "effective_spread_bps"), ">", "effective spread bps")
    add("Lệnh lớn khớp ít hơn thanh khoản cao", m("large_order", "fill_rate_pct"), m("high_liquidity", "fill_rate_pct"), "<", "fill rate %")
    add("Thời hạn ngắn khớp ít hơn thanh khoản cao", m("short_deadline", "fill_rate_pct"), m("high_liquidity", "fill_rate_pct"), "<", "fill rate %")
    full = d[d.fill_rate_pct >= 100 - 1e-9]
    ok = bool((full.opportunity_cost.abs() < 1e-6).all()) if len(full) else None
    out.append({"check": "Lệnh khớp đủ có opportunity cost = 0",
                "result": "SKIP" if ok is None else ("PASS" if ok else "FAIL"), "detail": f"{len(full)} lệnh khớp đủ"})
    return out


def _md_table(rows: list[dict], cols: list[str], fmt: Optional[dict] = None) -> str:
    fmt = fmt or {}
    head = "| " + " | ".join(cols) + " |\n|" + "|".join("---" for _ in cols) + "|\n"
    body = ""
    for r in rows:
        cells = []
        for c in cols:
            v = r.get(c)
            cells.append("–" if v is None or (isinstance(v, float) and v != v) else (fmt.get(c, "{}").format(v)))
        body += "| " + " | ".join(str(x).replace("|", "/") for x in cells) + " |\n"
    return head + body


def build_report(db: Optional[str] = None, orderbook_csv: Optional[str] = None, out_dir: Optional[str] = None,
                 tol_s: int = 60) -> dict:
    con = connect(db)
    try:
        formulas = formula_cases.run_all()
        indep = independent.verify_all(con, tol_s)
        dq = checks.run_checks(con, tol_s)
        real = real_data.run_real_validation(con, orderbook_csv)
        df = load_sim_frame(con)
        sc_table = scenario_table(df)
        direction = directional_checks(df)
        trace_example = None
        if not df.empty:
            r = con.execute("SELECT result_json FROM tca_results WHERE parent_order_id=?", (df.iloc[0].parent_order_id,)).fetchone()
            trace_example = {"parent_order_id": df.iloc[0].parent_order_id,
                             "trace": json.loads(r[0]).get("trace") if r else None}
    finally:
        con.close()

    errs = [i for i in dq["issues"] if i["severity"] == "ERROR"]
    warns = [i for i in dq["issues"] if i["severity"] == "WARN"]
    n_sim = int(len(df))
    n_sim_no_result = int((~df.has_result).sum()) if n_sim else 0
    failures = []
    if any(not c.passed for c in formulas):
        failures.append(f"{sum(not c.passed for c in formulas)} ca kiểm định công thức FAIL")
    if indep["mismatched"] or indep["errors"]:
        failures.append(f"{len(indep['mismatched']) + len(indep['errors'])} lệnh lệch/lỗi khi tính lại độc lập")
    if errs:
        failures.append(f"{len(errs)} lỗi dữ liệu mức ERROR")
    if n_sim_no_result:
        failures.append(f"{n_sim_no_result} lệnh mô phỏng không có kết quả TCA")
    if real.get("status") == "ISSUES":
        failures.append("dữ liệu NEO thật có lệch đối chiếu")
    summary = {
        "generated_at": datetime.now().isoformat(timespec="seconds"), "methodology_version": METHODOLOGY_VERSION,
        "ok": not failures, "failures": failures,
        "formula": {"total": len(formulas), "passed": sum(c.passed for c in formulas),
                    "failed": [c.__dict__ for c in formulas if not c.passed]},
        "independent": {"checked": indep["checked"], "matched": indep["matched"],
                        "mismatched": indep["mismatched"][:20], "errors": indep["errors"][:20]},
        "data_quality": {"errors": len(errs), "warnings": len(warns), "issues": dq["issues"][:200],
                         "provenance": dq["provenance"], "fills_total": dq["fills_total"],
                         "missing_snapshot_rate": dq["missing_snapshot_rate"],
                         "missing_snapshot_rate_by_source": dq["missing_snapshot_rate_by_source"]},
        "simulation": {"orders": n_sim, "scenarios": sc_table.to_dict("records") if len(sc_table) else [],
                       "directional_checks": direction},
        "real_data": real}

    out = Path(out_dir) if out_dir else get_report_dir()
    out.mkdir(parents=True, exist_ok=True)
    (out / "validation_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    if n_sim:
        df.to_csv(out / "simulation_orders.csv", index=False, encoding="utf-8-sig")
    (out / "validation_report.md").write_text(_markdown(summary, formulas, sc_table, trace_example), encoding="utf-8")
    summary["files"] = {k: str(out / v) for k, v in (("report", "validation_report.md"), ("summary", "validation_summary.json"),
                                                      ("orders", "simulation_orders.csv"))}
    return summary


def _markdown(s: dict, formulas, sc_table: pd.DataFrame, trace_example) -> str:
    L = [f"# EXECUTRACE – Báo cáo kiểm định (Phase 4)\n",
         f"- Thời điểm tạo: {s['generated_at']}\n- Methodology: `{s['methodology_version']}`\n",
         f"## Kết luận: {'✅ ĐẠT' if s['ok'] else '❌ CHƯA ĐẠT'}\n"]
    if s["failures"]:
        L += [f"- {f}\n" for f in s["failures"]]
    L.append("\n> Dữ liệu mô phỏng (SIMULATED) chỉ dùng để kiểm tra công thức và pipeline; **không phải lệnh khớp thực tế** "
             "và bộ 100 lệnh không đại diện thống kê cho thị trường.\n")

    L.append("\n## 1. Kiểm định công thức (spec §7)\n")
    L.append(_md_table([{"Nhóm": c.group, "Ca": c.name, "Kỳ vọng": c.expectation, "KQ": "PASS" if c.passed else "**FAIL**",
                         "Chi tiết": c.detail} for c in formulas], ["Nhóm", "Ca", "Kỳ vọng", "KQ", "Chi tiết"]))

    L.append("\n## 2. Mô phỏng theo sự kiện\n")
    sim = s["simulation"]
    if not sim["orders"]:
        L.append("Chưa chạy mô phỏng. Chạy `run simulate` rồi `run validate`.\n")
    else:
        L.append(f"{sim['orders']} lệnh, 6 kịch bản, chiều BUY/SELL luân phiên. Mọi bản ghi `source = SIMULATED`. "
                 "Chi phí trong bảng tính bằng bps của giá trị mục tiêu (target × decision).\n\n")
        rows = sc_table.to_dict("records")
        L.append(_md_table(rows, ["scenario", "n", "n_buy", "n_sell", "is_bps_mean", "is_bps_median", "fill_rate_mean",
                                  "quoted_spread_bps", "effective_spread_bps", "delay_bps", "execution_bps",
                                  "opportunity_bps", "explicit_bps"],
                           {c: "{:.1f}" for c in ("is_bps_mean", "is_bps_median", "fill_rate_mean", "quoted_spread_bps",
                                                   "effective_spread_bps", "delay_bps", "execution_bps",
                                                   "opportunity_bps", "explicit_bps")}))
        L.append("\n### Kiểm tra hợp lý theo kỳ vọng (không phải kiểm định thống kê)\n")
        L.append(_md_table(sim["directional_checks"], ["check", "result", "detail"]))

    L.append("\n## 3. Tính lại độc lập (số học chính xác, truy vấn SQL riêng)\n")
    i = s["independent"]
    L.append(f"- Đã đối chiếu **{i['checked']}** lệnh có kết quả TCA: khớp **{i['matched']}**, "
             f"lệch {len(i['mismatched'])}, lỗi {len(i['errors'])}.\n")
    for m in i["mismatched"][:10]:
        L.append(f"  - {m['parent_order_id']}: {m['diffs']}\n")

    dq = s["data_quality"]
    L.append("\n## 4. Chất lượng dữ liệu\n")
    L.append(f"- Lỗi (ERROR): **{dq['errors']}**; cảnh báo (WARN): **{dq['warnings']}**.\n")
    L.append(f"- Tỷ lệ fill thiếu snapshot hai chiều trong dung sai: "
             f"{'n/a' if dq['missing_snapshot_rate'] is None else format(dq['missing_snapshot_rate'], '.1%')} "
             f"(theo nguồn: {dq['missing_snapshot_rate_by_source']}).\n")
    L.append(f"- Nguồn dữ liệu: `{json.dumps(dq['provenance'], ensure_ascii=False)}`\n")
    if dq["issues"]:
        L.append("\n" + _md_table(dq["issues"][:40], ["severity", "code", "parent_order_id", "detail"]))

    r = s["real_data"]
    L.append("\n## 5. Dữ liệu NEO thật\n")
    if r["status"] == "NO_DATA":
        L.append(f"**{r['message']}**\n\nViệc cần làm: `run neo live` trong giờ giao dịch, đặt lệnh thật nhỏ, `run neo link`, "
                 "`run neo finalize`, rồi chạy lại `run validate` (có thể thêm `--orderbook file.csv`).\n")
    else:
        L.append(f"- Trạng thái: **{r['status']}**; số liệu NEO: `{r['neo']}`\n")
        sv = r["stream_vs_fills"]
        L.append(f"- Đối chiếu sự kiện lệnh với fill đã lưu: {sv['orders']} lệnh, lệch {sv['mismatches']}.\n")
        ei = r["event_integrity"]
        L.append(f"- Toàn vẹn sự kiện: {ei['events']} sự kiện, streamId trùng {ei['duplicate_stream_ids']} (đã chống trùng khi ghi), "
                 f"seq đảo thứ tự {ei['out_of_order_seq']}. {ei['note']}\n")
        if "orderbook" in r:
            L.append(f"- Đối chiếu orderBook: {r['orderbook']['orders']} lệnh, lệch {r['orderbook']['mismatches']}.\n")

    if trace_example and trace_example["trace"]:
        L.append("\n## 6. Ví dụ truy vết chỉ số về bản ghi nguồn\n")
        L.append(f"Lệnh `{trace_example['parent_order_id']}` (xem lệnh khác: `run validate --trace <parent_order_id>`):\n\n"
                 f"```json\n{json.dumps(trace_example['trace'], ensure_ascii=False, indent=2)}\n```\n")

    L.append("\n## Giới hạn\n- Simulator là mô hình đơn giản hoá (không phải máy khớp lệnh sàn); tham số là giả định, chưa hiệu chuẩn từ dữ liệu thật.\n"
             "- Phí/thuế trong mô phỏng là giả định (0,15% phí, 0,1% thuế bán), không phải biểu phí VPBankS.\n"
             "- `stockInfo` không có timestamp thị trường: snapshot NEO dùng giờ nhận (có độ trễ mạng).\n"
             "- Post-trade price movement chỉ là proxy, không phải tác động thị trường nhân quả.\n")
    return "".join(L)
