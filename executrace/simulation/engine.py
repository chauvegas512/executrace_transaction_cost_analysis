"""Mô phỏng MỘT parent order theo sự kiện (mỗi phút một sự kiện thị trường).

Quy tắc chống "nhìn tương lai":
  * Trạng thái thị trường được sinh tuần tự bằng MarketModel.next_state(); quyết định tại phút t chỉ dùng trạng thái t.
  * Child gửi ở phút t chỉ được thử khớp từ phút t+1 (độ trễ 1 phút), dùng báo giá của phút khớp.
  * Lịch gửi child không phụ thuộc thời hạn đánh giá -> chạy với thời hạn ngắn hơn cho kết quả trùng khớp đến thời điểm đó.
Đây là mô hình đơn giản hoá, KHÔNG phải máy khớp lệnh của sàn."""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Optional

from ..fees import FeeSchedule
from .market import MarketModel
from .scenarios import LOT, SESSION_MINUTES, Scenario, lot_ceil, lot_floor, tick_size

# Phí giả định cho mô phỏng (KHÔNG phải biểu phí VPBankS). Có thể đổi khi gọi simulate_order(..., fees=...).
SIM_FEES = FeeSchedule(commission_rate=0.0015, sell_tax_rate=0.001)


@dataclass
class SimOrder:
    parent: dict
    children: list = field(default_factory=list)
    fills: list = field(default_factory=list)
    snapshots: list = field(default_factory=list)
    meta: dict = field(default_factory=dict)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def simulate_order(sc: Scenario, idx: int, base_seed: int, side: str, day: date,
                   fees: FeeSchedule = SIM_FEES, deadline_min: Optional[int] = None) -> SimOrder:
    if side not in ("BUY", "SELL"):
        raise ValueError("side must be BUY or SELL")
    sign = 1 if side == "BUY" else -1
    seed = base_seed * 10_000 + idx
    prm = random.Random(seed ^ 0x5DEECE66D)          # RNG tham số: tách riêng khỏi RNG thị trường
    start_price = prm.choice(sc.start_prices)
    target = max(LOT, lot_floor(prm.uniform(*sc.target_range)))
    t_dec = prm.randint(5, 30)
    T = min(t_dec + (deadline_min if deadline_min is not None else sc.deadline_min), SESSION_MINUTES - 1)
    t_first = t_dec + sc.start_delay_min
    child_size = lot_ceil(target / sc.n_slices)

    pid, symbol = f"SIM-{idx:03d}", f"SIM{idx:03d}"
    open_dt = datetime.combine(day, time(9, 15))
    mkt = MarketModel(sc, start_price, seed, open_dt)
    for _ in range(t_dec):                              # khởi động thị trường đến lúc ra quyết định
        mkt.next_state(0.0)

    out = SimOrder(parent={}, meta={"scenario": sc.key, "seed": seed, "idx": idx, "t_decision": t_dec,
                                    "t_deadline": T, "target_qty": target, "side": side})
    unscheduled, executed, impact = target, 0, 0.0
    live: Optional[dict] = None
    decision_price = arrival_time = arrival_price = None
    n_child = n_fill = 0

    for t in range(t_dec, T + 1):
        st = mkt.next_state(impact)
        impact = 0.0
        out.snapshots.append({
            "snapshot_id": f"{pid}-S{t:03d}", "symbol": symbol, "timestamp": _iso(st.ts),
            "bid_price_1": st.bid, "bid_volume_1": st.bid_vol, "ask_price_1": st.ask, "ask_volume_1": st.ask_vol,
            "last_price": st.last, "total_volume": st.cum_volume, "total_value": st.cum_value,
            "source": "SIMULATED"})
        if t == t_dec:
            decision_price, decision_time = st.mid, _iso(st.ts)

        # 1) thử khớp child đang chờ bằng báo giá phút hiện tại (child gửi từ phút trước)
        if live is not None and live["submit_t"] < t:
            buy = side == "BUY"
            marketable = st.ask <= live["limit"] if buy else st.bid >= live["limit"]
            if marketable:
                px = st.ask if buy else st.bid
                avail = st.ask_vol if buy else st.bid_vol
                q = min(live["remaining"], lot_floor(sc.take_ratio * avail),
                        lot_floor(sc.participation_cap * st.minute_volume))
                if q >= LOT:
                    n_fill += 1
                    notional = px * q
                    com, tax, oth = fees.compute(side, notional)
                    out.fills.append({
                        "fill_id": f"{pid}-F{n_fill}", "child_order_id": live["row"]["child_order_id"],
                        "execution_time": _iso(st.ts), "execution_price": px, "execution_qty": q,
                        "commission": round(com), "tax": round(tax), "other_fees": round(oth),
                        "source": "SIMULATED"})
                    live["remaining"] -= q
                    executed += q
                    impact += sign * sc.impact_coeff_bps * q / st.minute_volume   # ảnh hưởng chỉ tới phút SAU
                    live["row"]["last_update_time"] = _iso(st.ts)
                    live["row"]["order_status"] = "FILLED" if live["remaining"] == 0 else "PARTIALLY_FILLED"
            if live["remaining"] == 0:
                live = None
            elif t - live["submit_t"] >= sc.child_ttl_min or t == T:
                live["row"]["order_status"] = "CANCELLED"
                live["row"]["last_update_time"] = _iso(st.ts)
                unscheduled += live["remaining"]
                live = None

        # 2) gửi child mới (chỉ dựa vào trạng thái phút t)
        if (t < T and live is None and unscheduled > 0 and t >= t_first
                and (t - t_first) % sc.child_every_min == 0):
            q = min(unscheduled, child_size)
            slack = sc.limit_slack_ticks * tick_size(st.mid)
            limit = st.ask + slack if side == "BUY" else st.bid - slack
            n_child += 1
            row = {"child_order_id": f"{pid}-C{n_child}", "parent_order_id": pid, "neo_order_id": None,
                   "order_type": "LO", "order_qty": q, "limit_price": limit, "submit_time": _iso(st.ts),
                   "last_update_time": _iso(st.ts), "order_status": "NEW", "source": "SIMULATED"}
            out.children.append(row)
            live = {"row": row, "remaining": q, "submit_t": t, "limit": limit}
            unscheduled -= q
            if arrival_time is None:
                arrival_time, arrival_price = _iso(st.ts), st.mid

        if t == T:
            evaluation_time, evaluation_price = _iso(st.ts), st.mid

    out.parent = {
        "parent_order_id": pid, "account_id": "SIMULATION", "symbol": symbol, "side": side,
        "target_qty": target, "decision_price": decision_price, "decision_time": decision_time,
        "arrival_price": arrival_price, "arrival_time": arrival_time,
        "evaluation_price": evaluation_price, "evaluation_time": evaluation_time,
        "status": "FILLED" if executed == target else ("PARTIAL" if executed else "UNFILLED"),
        "source": "SIMULATED"}
    return out
