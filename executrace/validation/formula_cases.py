"""Kiểm định công thức (spec mục 7 "Formula test cases") + các tính chất toán học.
Dùng chung cho pytest (tests/test_validation.py) và báo cáo (`python -m executrace validate`)."""
from __future__ import annotations

import random
from dataclasses import dataclass

from ..analytics.tca import Fill, calculate_tca


@dataclass
class CaseResult:
    group: str
    name: str
    expectation: str
    passed: bool
    detail: str = ""


def _run(side, fills, target=100, decision=10.0, arrival=10.0, evaluation=10.0, **kw):
    return calculate_tca(side=side, target_qty=target, decision_price=decision, arrival_price=arrival,
                         evaluation_price=evaluation, fills=fills, **kw)


def _case(group, name, expectation, fn) -> CaseResult:
    try:
        ok, detail = fn()
    except Exception as e:  # lỗi bất ngờ = FAIL, không làm sập báo cáo
        return CaseResult(group, name, expectation, False, f"{type(e).__name__}: {e}")
    return CaseResult(group, name, expectation, bool(ok), detail)


def _raises(fn, exc=ValueError) -> bool:
    try:
        fn()
    except exc:
        return True
    return False


def spec_cases() -> list[CaseResult]:
    G = "Spec §7"

    def buy_above():
        a, b = _run("BUY", [Fill(10.1, 100)]), _run("BUY", [Fill(10.2, 100)])
        return a.implementation_shortfall > 0 and b.implementation_shortfall > a.implementation_shortfall, \
            f"IS@10.1={a.implementation_shortfall:.2f}, IS@10.2={b.implementation_shortfall:.2f}"

    def sell_below():
        a, b = _run("SELL", [Fill(9.9, 100)]), _run("SELL", [Fill(9.8, 100)])
        return a.implementation_shortfall > 0 and b.implementation_shortfall > a.implementation_shortfall, \
            f"IS@9.9={a.implementation_shortfall:.2f}, IS@9.8={b.implementation_shortfall:.2f}"

    def buy_below():
        r = _run("BUY", [Fill(9.9, 100)])
        return r.implementation_shortfall < 0, f"IS={r.implementation_shortfall:.2f}"

    def sell_above():
        r = _run("SELL", [Fill(10.1, 100)])
        return r.implementation_shortfall < 0, f"IS={r.implementation_shortfall:.2f}"

    def full_fill():
        r = _run("BUY", [Fill(10.1, 60), Fill(10.2, 40)], arrival=10.0, evaluation=11.0)
        return r.opportunity_cost == 0 and r.unfilled_qty == 0, f"opportunity={r.opportunity_cost}"

    def no_fills():
        r = _run("BUY", [], arrival=10.0, evaluation=11.0)
        return (r.execution_cost == 0 and abs(r.opportunity_cost - 100.0) < 1e-9
                and r.average_execution_price is None), \
            f"execution={r.execution_cost}, opportunity={r.opportunity_cost}, avg={r.average_execution_price}"

    def no_fees():
        r = _run("BUY", [Fill(10.1, 100)])
        return r.explicit_cost == 0, f"explicit={r.explicit_cost}"

    def overfill():
        return _raises(lambda: _run("BUY", [Fill(10.0, 101)])), "ValueError khi Σqty > target"

    return [
        _case(G, "BUY khớp trên decision", "IS bất lợi, tăng khi giá khớp xa hơn", buy_above),
        _case(G, "SELL khớp dưới decision", "IS bất lợi, tăng khi giá khớp xa hơn", sell_below),
        _case(G, "BUY khớp dưới decision", "IS có thể có lợi (< 0)", buy_below),
        _case(G, "SELL khớp trên decision", "IS có thể có lợi (< 0)", sell_above),
        _case(G, "Khớp đủ", "Opportunity cost = 0", full_fill),
        _case(G, "Không có fill", "Execution cost = 0; opportunity cost còn lại", no_fills),
        _case(G, "Không có phí", "Explicit cost = 0", no_fees),
        _case(G, "Fill vượt target", "Validation error", overfill),
    ]


def property_cases(n: int = 500, seed: int = 7) -> list[CaseResult]:
    G = "Tính chất"
    rng = random.Random(seed)

    def rand_case():
        side = rng.choice(["BUY", "SELL"])
        target = rng.randint(1, 50) * 100
        pd_ = rng.uniform(5_000, 90_000)
        pa = pd_ * (1 + rng.uniform(-0.03, 0.03))
        pt = pa * (1 + rng.uniform(-0.05, 0.05))
        left, fills = target, []
        for _ in range(rng.randint(0, 5)):
            if left <= 0:
                break
            q = min(left, rng.randint(1, 30) * 100)
            left -= q
            fills.append(Fill(pa * (1 + rng.uniform(-0.02, 0.02)), q, rng.uniform(0, 5_000),
                              pa * (1 + rng.uniform(-0.01, 0.01))))
        return side, target, pd_, pa, pt, fills

    def identity():
        worst = 0.0
        for _ in range(n):
            side, tq, pd_, pa, pt, fills = rand_case()
            r = calculate_tca(side=side, target_qty=tq, decision_price=pd_, arrival_price=pa,
                              evaluation_price=pt, fills=fills)
            s = 1 if side == "BUY" else -1
            ex = sum(f.execution_qty for f in fills)
            direct = s * (sum(f.execution_qty * (f.execution_price - pd_) for f in fills)
                          + (tq - ex) * (pt - pd_)) + sum(f.fees for f in fills)
            comp = r.delay_cost + r.execution_cost + r.opportunity_cost + r.explicit_cost
            worst = max(worst, abs(direct - r.implementation_shortfall), abs(comp - r.implementation_shortfall))
        return worst < 1e-6, f"{n} ca ngẫu nhiên; sai lệch lớn nhất {worst:.2e} VND"

    def mirror():
        worst = 0.0
        for _ in range(n):
            side, tq, pd_, pa, pt, fills = rand_case()
            m = lambda x: 2 * pd_ - x
            other = "SELL" if side == "BUY" else "BUY"
            a = calculate_tca(side=side, target_qty=tq, decision_price=pd_, arrival_price=pa,
                              evaluation_price=pt, fills=fills)
            b = calculate_tca(side=other, target_qty=tq, decision_price=pd_, arrival_price=m(pa),
                              evaluation_price=m(pt),
                              fills=[Fill(m(f.execution_price), f.execution_qty, f.fees, m(f.midpoint_at_fill))
                                     for f in fills])
            worst = max(worst, abs(a.implementation_shortfall - b.implementation_shortfall))
        return worst < 1e-6, f"IS(BUY) = IS(SELL phản chiếu qua decision); sai lệch lớn nhất {worst:.2e}"

    def scale():
        worst = 0.0
        for _ in range(n // 5):
            side, tq, pd_, pa, pt, fills = rand_case()
            k = rng.uniform(0.5, 20)
            a = calculate_tca(side=side, target_qty=tq, decision_price=pd_, arrival_price=pa,
                              evaluation_price=pt, fills=fills)
            b = calculate_tca(side=side, target_qty=tq, decision_price=pd_ * k, arrival_price=pa * k,
                              evaluation_price=pt * k,
                              fills=[Fill(f.execution_price * k, f.execution_qty, f.fees * k,
                                          f.midpoint_at_fill * k) for f in fills])
            worst = max(worst, abs(a.implementation_shortfall_bps - b.implementation_shortfall_bps))
            if abs(b.implementation_shortfall - a.implementation_shortfall * k) > 1e-6 * max(1, abs(b.implementation_shortfall)):
                return False, "IS không co giãn tuyến tính theo đơn vị tiền"
        return worst < 1e-6, f"bps bất biến khi nhân giá/phí với hằng số; sai lệch lớn nhất {worst:.2e}"

    def bps_denominator():
        r = _run("BUY", [Fill(10.0, 40)], decision=10.0, arrival=10.0, evaluation=11.0)
        expect = 60.0 / (100 * 10.0) * 10_000
        return abs(r.implementation_shortfall_bps - expect) < 1e-9, f"{r.implementation_shortfall_bps:.4f} bps (mẫu số = target × decision)"

    def averages():
        r = _run("BUY", [Fill(10.0, 30), Fill(10.4, 70)])
        return abs(r.average_execution_price - 10.28) < 1e-9 and r.fill_rate_pct == 100, \
            f"avg={r.average_execution_price}, fill rate={r.fill_rate_pct}"

    def invalid_inputs():
        bad = [lambda: _run("BUY", [Fill(0, 10)]), lambda: _run("BUY", [Fill(10, 0)]),
               lambda: _run("BUY", [Fill(10, 10, fees=-1)]), lambda: _run("HOLD", []),
               lambda: _run("BUY", [], target=0), lambda: _run("BUY", [], decision=0),
               lambda: _run("BUY", [], arrival=-1), lambda: _run("BUY", [], evaluation=0)]
        ok = [_raises(f) for f in bad]
        return all(ok), f"{sum(ok)}/{len(ok)} đầu vào sai bị từ chối"

    def vwap_sign():
        b = _run("BUY", [Fill(10.5, 100)], market_vwap=10.0).vwap_cost_bps
        s = _run("SELL", [Fill(10.5, 100)], market_vwap=10.0).vwap_cost_bps
        return b > 0 and s < 0, f"BUY trả cao hơn VWAP: {b:.1f} bps; SELL bán cao hơn VWAP: {s:.1f} bps"

    def eff_sign():
        b = _run("BUY", [Fill(10.1, 100, midpoint_at_fill=10.0)]).effective_spread_bps
        s = _run("SELL", [Fill(10.1, 100, midpoint_at_fill=10.0)]).effective_spread_bps
        return b > 0 and s < 0, f"BUY trên mid: {b:.1f} bps; SELL trên mid: {s:.1f} bps"

    def quoted():
        ok = _run("BUY", [], quoted_bid=10.0, quoted_ask=10.1)
        bad = _run("BUY", [], quoted_bid=10.1, quoted_ask=10.0)
        exp = 0.1 / 10.05 * 10_000
        return (abs(ok.quoted_spread_bps - exp) < 1e-9 and bad.quoted_spread_bps is None
                and any("Quoted spread unavailable" in w for w in bad.warnings)), \
            f"hợp lệ: {ok.quoted_spread_bps:.2f} bps; bid>ask -> None + cảnh báo"

    return [
        _case(G, "Đồng nhất thức phân rã", "IS = Delay + Execution + Opportunity + Explicit = công thức trực tiếp", identity),
        _case(G, "Đối xứng BUY/SELL", "Phản chiếu giá qua decision đổi chiều -> IS giữ nguyên", mirror),
        _case(G, "Bất biến theo đơn vị", "Nhân giá & phí với k: IS×k, bps không đổi", scale),
        _case(G, "Mẫu số bps", "IS_bps = IS / (target × decision) × 10.000", bps_denominator),
        _case(G, "Giá TB & fill rate", "Giá TB gia quyền theo KL; fill rate = Σq/Q", averages),
        _case(G, "Từ chối đầu vào sai", "Giá/KL ≤ 0, phí âm, side sai, target ≤ 0", invalid_inputs),
        _case(G, "Dấu của VWAP cost", "Trả cao hơn VWAP là bất lợi", vwap_sign),
        _case(G, "Dấu của effective spread", "Mua trên mid bất lợi, bán trên mid có lợi", eff_sign),
        _case(G, "Quoted spread", "Công thức đúng; bid > ask -> không tính + cảnh báo", quoted),
    ]


def run_all() -> list[CaseResult]:
    return spec_cases() + property_cases()
