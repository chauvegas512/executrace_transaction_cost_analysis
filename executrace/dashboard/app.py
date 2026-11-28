"""EXECUTRACE – Phase 2: Streamlit dashboard & visualization.  Chạy: streamlit run app.py"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # chạy trực tiếp bằng `streamlit run` vẫn import được

import json
from datetime import datetime, time
from textwrap import dedent

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from executrace.config import get_db_path, get_report_dir
from executrace.dashboard import adapter as ad

st.set_page_config(page_title="EXECUTRACE", page_icon="📉", layout="wide")

SRC_ICON = {"NEO": "🟢 NEO", "SIMULATED": "🟡 SIMULATED", "USER_INPUT": "🔵 USER_INPUT"}


# ----------------------------------------------------------------- helpers
def fmt_vnd(x) -> str:
    return "–" if x is None or pd.isna(x) else f"{x:,.0f} ₫"


def fmt_bps(x) -> str:
    return "–" if x is None or pd.isna(x) else f"{x:,.2f} bps"


def fmt_pct(x) -> str:
    return "–" if x is None or pd.isna(x) else f"{x:,.1f}%"


@st.cache_data(ttl=10)
def get_parents() -> pd.DataFrame:
    return ad.load_parents()


def pick_order(key: str) -> str | None:
    parents = get_parents()
    if parents.empty:
        st.info("Chưa có parent order. Chạy mô phỏng hoặc tạo parent order thủ công.")
        return None
    labels = {
        r.parent_order_id: f"{r.parent_order_id} · {r.symbol} · {r.side} · {int(r.target_qty):,} · {r.source}"
        + (f" · {r.scenario}" if isinstance(r.scenario, str) else "")
        for r in parents.itertuples()
    }
    return st.sidebar.selectbox("Parent order", list(labels), format_func=labels.get, key=key)


def provenance_banner(counts: dict[str, int]) -> None:
    if not counts:
        return
    st.caption("Nguồn dữ liệu:  " + "   ".join(f"{SRC_ICON.get(k, k)} ({v})" for k, v in counts.items()))
    if "SIMULATED" in counts:
        st.warning("Đơn này chứa dữ liệu **SIMULATED**. Không được trình bày như lệnh khớp thực tế.")


def show_flags(flags: list[str], extra: list[str] | None = None) -> None:
    for f in (extra or []) + flags:
        st.warning(f, icon="⚠️")


# ----------------------------------------------------------------- screen 1
def screen_create() -> None:
    st.subheader("Khai báo lệnh cần phân tích")
    with st.form("create_parent"):
        c1, c2, c3 = st.columns(3)
        symbol = c1.text_input("Mã cổ phiếu", "MWG")
        side = c2.selectbox("Chiều giao dịch", ["BUY", "SELL"])
        qty = c3.number_input("Số lượng muốn phân tích (cổ phiếu)", min_value=100, step=100, value=10_000)
        c4, c5, c6 = st.columns(3)
        dp = c4.number_input("Giá tại thời điểm quyết định (VND)", min_value=0.0, step=50.0, value=0.0,
                             format="%.0f")
        d_date = c5.date_input("Ngày quyết định", datetime.now().date())
        d_time = c6.time_input("Giờ quyết định", time(9, 15))
        c7, c8 = st.columns(2)
        e_date = c7.date_input("Ngày kết thúc đánh giá", datetime.now().date(), key="e_date")
        e_time = c8.time_input("Giờ kết thúc đánh giá", time(14, 30))
        ok = st.form_submit_button("Lưu lệnh cần phân tích", type="primary")

    if ok:
        errs = []
        if not symbol.strip():
            errs.append("Mã cổ phiếu không được để trống.")
        if dp <= 0:
            errs.append("Giá tại thời điểm quyết định phải lớn hơn 0.")
        dec_t, eva_t = datetime.combine(d_date, d_time), datetime.combine(e_date, e_time)
        if eva_t <= dec_t:
            errs.append("Thời điểm kết thúc đánh giá phải sau thời điểm quyết định.")
        if errs:
            for e in errs:
                st.error(e)
            return
        pid = ad.insert_parent(symbol, side, qty, dp, dec_t, eva_t)
        get_parents.clear()
        st.success(f"Đã lưu lệnh {pid}. Đây chưa phải lệnh gửi lên công ty chứng khoán.")
        st.info("TCA thực chỉ có sau khi database có fills NEO được liên kết với lệnh này và đủ giá benchmark.")
        snap = ad.latest_snapshot(symbol)
        if snap:
            st.caption(f"Snapshot NEO gần nhất: {snap['timestamp']} · bid {snap['bid_price_1']:,.0f} / "
                       f"ask {snap['ask_price_1']:,.0f}. Arrival/evaluation sẽ được chụp theo thời điểm lệnh.")
        else:
            st.caption("Chưa có snapshot NEO cho mã này; arrival/evaluation price sẽ được để trống cho đến khi có dữ liệu.")


# ----------------------------------------------------------------- screen 2
def screen_monitor(pid: str | None = None) -> None:
    st.header("Execution Monitor")
    pid = pid or pick_order("mon_pid")
    if not pid:
        return
    b = ad.load_bundle(pid)
    p, fills, snaps, children = b["parent"], b["fills"], b["snapshots"], b["children"]

    q_exec = int(fills["execution_qty"].sum()) if not fills.empty else 0
    avg = (fills["notional"].sum() / q_exec) if q_exec else None
    c = st.columns(6)
    c[0].metric("Trạng thái", p["status"])
    c[1].metric("Target", f"{int(p['target_qty']):,}")
    c[2].metric("Đã khớp", f"{q_exec:,}")
    c[3].metric("Còn lại", f"{max(int(p['target_qty']) - q_exec, 0):,}")
    c[4].metric("Fill rate", fmt_pct(q_exec / p["target_qty"] * 100))
    c[5].metric("Giá khớp TB", fmt_vnd(avg))
    provenance_banner(ad.provenance(b))

    fig = go.Figure()
    if not snaps.empty:
        fig.add_trace(go.Scatter(x=snaps["timestamp"], y=snaps["mid"], mode="lines", name="Midpoint",
                                 line=dict(width=1.5)))
        fig.add_trace(go.Scatter(x=snaps["timestamp"], y=snaps["bid_price_1"], mode="lines", name="Bid",
                                 line=dict(width=0.6, dash="dot")))
        fig.add_trace(go.Scatter(x=snaps["timestamp"], y=snaps["ask_price_1"], mode="lines", name="Ask",
                                 line=dict(width=0.6, dash="dot")))
    if not fills.empty:
        fig.add_trace(go.Scatter(
            x=fills["execution_time"], y=fills["execution_price"], mode="markers", name="Fills",
            marker=dict(size=(fills["execution_qty"] / fills["execution_qty"].max() * 22 + 6),
                        symbol="diamond", line=dict(width=1)),
            customdata=fills[["execution_qty", "child_order_id"]],
            hovertemplate="%{x}<br>Giá %{y:,.0f}<br>SL %{customdata[0]:,}<br>%{customdata[1]}<extra></extra>"))
    for key, label in (("decision_price", "Decision"), ("arrival_price", "Arrival"),
                       ("evaluation_price", "Evaluation")):
        if pd.notna(p.get(key)):
            fig.add_hline(y=p[key], line_dash="dash", line_width=1, annotation_text=f"{label} {p[key]:,.0f}",
                          annotation_position="top left")
    fig.update_layout(title="Fill timeline vs. market", height=460, hovermode="x unified",
                      margin=dict(l=10, r=10, t=50, b=10), yaxis_title="Giá (VND)")
    st.plotly_chart(fig, width="stretch")

    if not fills.empty:
        cum = fills.assign(cum_qty=fills["execution_qty"].cumsum())
        f2 = go.Figure(go.Scatter(x=cum["execution_time"], y=cum["cum_qty"], mode="lines+markers",
                                  line_shape="hv", name="Khối lượng khớp lũy kế"))
        f2.add_hline(y=p["target_qty"], line_dash="dash", annotation_text="Target")
        f2.update_layout(title="Tiến độ khớp lệnh", height=300, margin=dict(l=10, r=10, t=50, b=10))
        st.plotly_chart(f2, width="stretch")

    t1, t2 = st.tabs(["Child orders", "Fills"])
    t1.dataframe(children, width="stretch", hide_index=True)
    t2.dataframe(fills, width="stretch", hide_index=True)


# ----------------------------------------------------------------- screen 3
def waterfall(r: dict) -> go.Figure:
    parts = [("Delay", r["delay_cost"]), ("Execution", r["execution_cost"]),
             ("Opportunity", r["opportunity_cost"]), ("Explicit", r["explicit_cost"])]
    parts = [(n, v if v is not None else 0.0) for n, v in parts]
    fig = go.Figure(go.Waterfall(
        x=[n for n, _ in parts] + ["Implementation Shortfall"],
        y=[v for _, v in parts] + [0],
        measure=["relative"] * len(parts) + ["total"],
        text=[f"{v:,.0f}" for _, v in parts] + [f"{sum(v for _, v in parts):,.0f}"],
        increasing=dict(marker=dict(color="#d62728")),   # chi phí bất lợi
        decreasing=dict(marker=dict(color="#2ca02c")),   # có lợi
        totals=dict(marker=dict(color="#1f77b4")),
    ))
    fig.update_layout(title="Cost attribution (VND) — dương = bất lợi cho nhà đầu tư",
                      height=420, margin=dict(l=10, r=10, t=50, b=10), showlegend=False)
    return fig


def screen_tca(pid: str | None = None) -> None:
    st.header("TCA Analysis")
    pid = pid or pick_order("tca_pid")
    if not pid:
        return
    b = ad.load_bundle(pid)
    p = b["parent"]

    if st.button("Tính lại TCA"):
        try:
            ad.recalculate(pid)
            st.toast("Đã tính lại.")
        except ad.TCAUnavailable as e:
            st.error(f"Chưa tính được: {e}")

    r = ad.load_result(pid)
    if r is None:
        st.info("Lệnh này chưa có kết quả TCA. Parent order thủ công chỉ tạo thông tin lệnh; "
                "cần có fills và benchmark thị trường từ dữ liệu mô phỏng hoặc NEO.")
        show_flags(ad.quality_flags(b))
        return

    if r["is_vnd"] is None:
        st.error("Không tìm thấy giá trị Implementation Shortfall trong result_json. Hãy sửa KEYS trong adapter.py "
                 "cho khớp tên key bên dưới.")
        st.json(r["_raw"])
        return
    with st.expander("Raw result_json"):
        st.json(r["_raw"])

    k = st.columns(4)
    k[0].metric("Implementation Shortfall", fmt_vnd(r["is_vnd"]))
    k[1].metric("IS (bps)", fmt_bps(r["is_bps"]))
    k[2].metric("Giá khớp TB", fmt_vnd(r["avg_price"]))
    k[3].metric("Fill rate", fmt_pct(r["fill_rate"]))
    provenance_banner(ad.provenance(b))

    left, right = st.columns([3, 2])
    with left:
        st.plotly_chart(waterfall(r), width="stretch")
    with right:
        tot = r["is_vnd"] or 0
        comp = pd.DataFrame({
            "Thành phần": ["Delay", "Execution", "Opportunity", "Explicit"],
            "VND": [r["delay_cost"], r["execution_cost"], r["opportunity_cost"], r["explicit_cost"]],
        })
        notional = p["target_qty"] * p["decision_price"]
        comp["bps"] = comp["VND"] / notional * 1e4
        comp["% IS"] = comp["VND"] / tot * 100 if tot else None
        st.dataframe(comp.style.format({"VND": "{:,.0f}", "bps": "{:,.2f}", "% IS": "{:,.1f}"}),
                     width="stretch", hide_index=True)
        residual = (tot - comp["VND"].fillna(0).sum())
        st.caption(f"Kiểm tra cộng: IS − Σ thành phần = {residual:,.2f} VND")

    st.subheader("Execution quality")
    q = st.columns(4)
    q[0].metric("Quoted spread (TB)", fmt_bps(r["quoted_spread_bps"]))
    q[1].metric("Effective spread (TB)", fmt_bps(r["effective_spread_bps"]))
    q[2].metric("VWAP cost", fmt_bps(r["vwap_cost_bps"]),
                help="Chỉ hợp lệ khi có volume/value toàn thị trường trong đúng khoảng thực thi.")
    q[3].metric("Post-trade price movement (proxy)", fmt_bps(r["impact_proxy_bps"]),
                help="Proxy, KHÔNG phải market impact nhân quả.")
    if r["vwap_cost_bps"] is None:
        st.caption("VWAP cost: không có dữ liệu thị trường đủ điều kiện nên không hiển thị.")

    b_snaps, fills = b["snapshots"], b["fills"]
    if not fills.empty and not b_snaps.empty:
        eff = pd.merge_asof(fills.sort_values("execution_time"),
                            b_snaps.sort_values("timestamp")[["timestamp", "mid"]],
                            left_on="execution_time", right_on="timestamp",
                            direction="backward", tolerance=pd.Timedelta(seconds=60))
        s = 1 if p["side"] == "BUY" else -1
        eff["effective_spread_bps"] = 2 * s * (eff["execution_price"] - eff["mid"]) / eff["mid"] * 1e4
        fig = go.Figure(go.Bar(x=eff["execution_time"], y=eff["effective_spread_bps"],
                               marker_color=["#d62728" if v > 0 else "#2ca02c"
                                             for v in eff["effective_spread_bps"].fillna(0)]))
        fig.update_layout(title="Effective spread theo từng fill (midpoint trước hoặc tại thời điểm khớp)",
                          height=320, margin=dict(l=10, r=10, t=50, b=10), yaxis_title="bps")
        st.plotly_chart(fig, width="stretch")

    st.subheader("Cảnh báo chất lượng dữ liệu")
    flags = ad.quality_flags(b)
    if flags or r["warnings"]:
        show_flags(flags, [str(w) for w in r["warnings"]])
    else:
        st.success("Không có cảnh báo.")
    st.caption(f"Methodology: {r['methodology_version']} · tính lúc {r['calculation_time']}")


# ----------------------------------------------------------------- screen 4
def screen_report(pid: str | None = None) -> None:
    st.header("Order Report")
    st.caption("Bản xem trước và export cơ bản. Báo cáo hoàn chỉnh thuộc Phase 4.")
    pid = pid or pick_order("rep_pid")
    if not pid:
        return
    b = ad.load_bundle(pid)
    r = ad.load_result(pid)
    prov = ad.provenance(b)
    provenance_banner(prov)

    def ser(df: pd.DataFrame) -> list[dict]:
        return json.loads(df.to_json(orient="records", date_format="iso"))

    payload = {
        "order": json.loads(pd.Series(b["parent"]).to_json(date_format="iso")),
        "benchmarks": {"decision": b["parent"].get("decision_price"),
                       "arrival": b["parent"].get("arrival_price"),
                       "evaluation": b["parent"].get("evaluation_price")},
        "child_orders": ser(b["children"]),
        "fills": ser(b["fills"]),
        "tca_result": r,
        "provenance": prov,
        "data_quality_flags": ad.quality_flags(b),
        "methodology_version": r["methodology_version"] if r else None,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    st.json(payload, expanded=False)
    c1, c2 = st.columns(2)
    c1.download_button("Tải JSON", json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                       file_name=f"{pid}_report.json", mime="application/json")
    c2.download_button("Tải fills (CSV)", b["fills"].to_csv(index=False),
                       file_name=f"{pid}_fills.csv", mime="text/csv")


# ----------------------------------------------------------------- validation
def render_validation(s: dict) -> None:
    import plotly.express as px

    (st.success if s["ok"] else st.error)(("ĐẠT" if s["ok"] else "CHƯA ĐẠT") + " · " + s["generated_at"]
                                          + ("" if s["ok"] else " · " + "; ".join(s["failures"])))
    c = st.columns(4)
    c[0].metric("Công thức", f"{s['formula']['passed']}/{s['formula']['total']}")
    c[1].metric("Tính lại độc lập", f"{s['independent']['matched']}/{s['independent']['checked']}")
    c[2].metric("Lỗi / cảnh báo dữ liệu", f"{s['data_quality']['errors']} / {s['data_quality']['warnings']}")
    c[3].metric("Dữ liệu NEO thật", s["real_data"]["status"])
    if s["real_data"]["status"] == "NO_DATA":
        st.warning(s["real_data"]["message"] + " Trạng thái này chỉ áp dụng cho kiểm định NEO thật; "
                   "dữ liệu mô phỏng được báo cáo riêng.")
    sc = s["simulation"]["scenarios"]
    if sc:
        st.subheader("Theo kịch bản mô phỏng (SIMULATED)")
        st.dataframe(pd.DataFrame(sc), width="stretch", hide_index=True)
        csv = get_report_dir() / "simulation_orders.csv"
        if csv.exists():
            df = pd.read_csv(csv)
            fig = px.box(df[df.has_result], x="scenario", y="is_bps", color="side", points="all",
                         title="Phân phối IS (bps) theo kịch bản và chiều lệnh")
            st.plotly_chart(fig, width="stretch")
        st.subheader("Kiểm tra hợp lý theo kỳ vọng")
        st.dataframe(pd.DataFrame(s["simulation"]["directional_checks"]), width="stretch", hide_index=True)
        st.caption("Dữ liệu mô phỏng chỉ để kiểm tra công thức/pipeline, không phải lệnh khớp thực tế hay mẫu đại diện thị trường.")
    if s["data_quality"]["issues"]:
        st.subheader("Vấn đề dữ liệu")
        st.dataframe(pd.DataFrame(s["data_quality"]["issues"]), width="stretch", hide_index=True)


# ----------------------------------------------------------------- simulated page
def screen_simulated() -> None:
    from executrace.validation.report import build_report

    st.header("Mô phỏng")
    st.caption("Tạo dữ liệu giả lập để xem TCA và kiểm tra pipeline. Kết quả không phải giao dịch thật.")
    if "simulation_message" in st.session_state:
        st.success(st.session_state.pop("simulation_message"))

    parents = get_parents()
    simulated = parents[parents["source"] == "SIMULATED"]
    c1, c2 = st.columns(2)
    c1.metric("Lệnh mô phỏng đang lưu", f"{len(simulated):,}")
    c2.metric("Database", Path(get_db_path()).name)

    with st.form("run_simulation_form"):
        c1, c2 = st.columns(2)
        n = c1.number_input("Số lệnh muốn mô phỏng", min_value=1, max_value=10_000, value=100, step=10)
        seed = c2.number_input("Seed (để chạy lại cùng kết quả)", min_value=0, value=42, step=1)
        run_sim = st.form_submit_button("Chạy mô phỏng, phân tích TCA và kiểm định", type="primary")

    if run_sim:
        from executrace.simulation.runner import run_simulation

        with st.spinner(f"Đang mô phỏng {int(n):,} lệnh, tính TCA và kiểm định..."):
            rows = run_simulation(int(n), int(seed))
            get_parents.clear()
            report = build_report()
        st.session_state["latest_simulation"] = rows
        st.session_state["latest_validation"] = report
        st.session_state["simulation_message"] = (
            f"Đã xử lý {len(rows):,} lệnh mô phỏng. Kết quả TCA và validation đã cập nhật."
        )
        st.rerun()

    if st.button("Kiểm định database đang lưu"):
        with st.spinner("Đang kiểm định dữ liệu..."):
            st.session_state["latest_validation"] = build_report()

    rows = st.session_state.get("latest_simulation")
    if rows is not None:
        successful = [r for r in rows if r.get("is_bps") is not None]
        c = st.columns(4)
        c[0].metric("Lệnh đã mô phỏng", f"{len(rows):,}")
        c[1].metric("IS trung bình", fmt_bps(sum(r["is_bps"] for r in successful) / len(successful))
                    if successful else "–")
        c[2].metric("Fill rate trung bình", fmt_pct(
            sum(r["fill_rate_pct"] for r in successful) / len(successful)) if successful else "–")
        c[3].metric("Lỗi tính TCA", f"{len(rows) - len(successful):,}")

    report = st.session_state.get("latest_validation")
    report_path = get_report_dir() / "validation_summary.json"
    if report is None and report_path.exists():
        report = json.loads(report_path.read_text(encoding="utf-8"))
    if report is not None:
        st.divider()
        st.subheader("Kiểm định")
        render_validation(report)
        report_file = get_report_dir() / "validation_report.md"
        if report_file.exists():
            st.download_button("Tải báo cáo validation",
                               report_file.read_text(encoding="utf-8"),
                               file_name="validation_report.md", mime="text/markdown")

    st.divider()
    st.subheader("Phân tích TCA theo lệnh mô phỏng")
    if simulated.empty:
        st.info("Chưa có lệnh mô phỏng. Nhập số lượng ở trên rồi bấm nút chạy mô phỏng.")
    else:
        labels = {
            r.parent_order_id: f"{r.parent_order_id} · {r.symbol} · {r.side} · "
                               f"{int(r.target_qty):,} · " +
                               ("Có TCA" if r.has_tca_result else "Chưa có TCA")
            for r in simulated.itertuples()
        }
        default_index = next((i for i, value in enumerate(simulated["has_tca_result"]) if value), 0)
        pid = st.selectbox("Chọn lệnh mô phỏng", list(labels), index=default_index,
                           format_func=labels.get, key="simulated_order")
        screen_tca(pid)
        with st.expander("Theo dõi lệnh và tải báo cáo"):
            screen_monitor(pid)
            screen_report(pid)


# ----------------------------------------------------------------- real-data page
def screen_real_data() -> None:
    st.header("Phân tích dữ liệu thực")
    st.caption("Ghi nhận lệnh thật và xem TCA từ fills/snapshots NEO đã lưu trong database.")
    st.warning("Trang này không gửi lệnh giao dịch. Chỉ nhập lệnh bạn đã quyết định theo dõi; "
               "TCA thực chỉ có sau khi dữ liệu khớp NEO và giá benchmark được lưu.")

    counts = ad.load_neo_counts()
    c = st.columns(3)
    c[0].metric("Child orders NEO", f"{counts['child_orders']:,}")
    c[1].metric("Fills NEO", f"{counts['execution_fills']:,}")
    c[2].metric("Market snapshots NEO", f"{counts['market_snapshots']:,}")

    screen_create()
    parents = get_parents()
    real_orders = parents[parents["source"] != "SIMULATED"]
    real_fills = real_orders[real_orders["neo_fill_count"] > 0]
    waiting = real_orders[real_orders["neo_fill_count"] == 0]

    if not waiting.empty:
        with st.expander(f"Lệnh đang chờ dữ liệu NEO ({len(waiting)})"):
            st.dataframe(waiting[["parent_order_id", "symbol", "side", "target_qty",
                                  "decision_time", "neo_fill_count", "has_tca_result"]],
                         width="stretch", hide_index=True)

    st.subheader("Kết quả TCA từ dữ liệu thực")
    if real_fills.empty:
        st.info("Chưa có lệnh nào có fill NEO được liên kết. Sau khi thu thập và liên kết fills, "
                "lệnh sẽ xuất hiện ở đây để phân tích.")
    else:
        labels = {
            r.parent_order_id: f"{r.parent_order_id} · {r.symbol} · {r.side} · "
                               f"{int(r.target_qty):,} · {int(r.neo_fill_count):,} fills NEO · "
                               + ("Có TCA" if r.has_tca_result else "Chờ benchmark/TCA")
            for r in real_fills.itertuples()
        }
        default_index = next((i for i, value in enumerate(real_fills["has_tca_result"]) if value), 0)
        pid = st.selectbox("Chọn lệnh thực cần phân tích", list(labels), index=default_index,
                           format_func=labels.get, key="real_order")
        screen_tca(pid)
        with st.expander("Theo dõi fills và tải báo cáo"):
            screen_monitor(pid)
            screen_report(pid)

    with st.expander("Lưu ý về NEO và xem dữ liệu ngoài giờ"):
        st.markdown(dedent(r"""
            - Trong giờ giao dịch, chạy `.\run neo live --symbols MWG` để ghi snapshots và sự kiện NEO vào database; cần cấu hình đăng nhập NEO trong `.env`.
            - Liên kết `orderId` bằng `.\run neo link --neo-order-id <orderId> --parent-id <PO-id>`, rồi chạy `.\run neo finalize --parent-id <PO-id>` sau thời điểm đánh giá.
            - Ngoài giờ, dashboard chỉ phân tích dữ liệu đã lưu. `.\run neo record` tạo JSONL, chưa ghi vào DB; nạp file sau bằng `.\run neo replay --file neo_raw.jsonl`.
            - Thiếu fills, snapshots hoặc benchmark thì TCA sẽ báo thiếu dữ liệu, không tự tạo kết quả giả.
        """).strip())


# ----------------------------------------------------------------- app navigation
def main() -> None:
    from executrace.data.database import initialize_database

    initialize_database()
    st.title("EXECUTRACE")
    st.caption("Phân tích chi phí thực thi lệnh (TCA) — cổ phiếu Việt Nam.")
    st.sidebar.title("EXECUTRACE")
    page = st.sidebar.radio("Chọn trang", ["Mô phỏng", "Dữ liệu thực"])
    if page == "Mô phỏng":
        screen_simulated()
    else:
        screen_real_data()


try:
    main()
except Exception as exc:  # hiển thị lỗi DB/schema rõ ràng thay vì traceback
    st.error(f"Lỗi khi tải dữ liệu: {exc}")
    st.caption(f"DB hiện tại: `{get_db_path()}` — đổi bằng biến môi trường EXECUTRACE_DB.")
    raise
