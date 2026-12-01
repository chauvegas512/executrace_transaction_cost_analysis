"""Order-level TCA engine. Prices and fees use the same currency unit."""
from dataclasses import dataclass, asdict
from typing import Iterable, Optional


@dataclass(frozen=True)
class Fill:
    execution_price: float
    execution_qty: int
    fees: float = 0.0
    midpoint_at_fill: Optional[float] = None
    timestamp: Optional[str] = None


@dataclass(frozen=True)
class TCAResult:
    target_qty: int
    executed_qty: int
    unfilled_qty: int
    fill_rate_pct: float
    average_execution_price: Optional[float]
    delay_cost: float
    execution_cost: float
    opportunity_cost: float
    explicit_cost: float
    implementation_shortfall: float
    implementation_shortfall_bps: float
    quoted_spread_bps: Optional[float]
    effective_spread_bps: Optional[float]
    vwap_cost_bps: Optional[float]
    warnings: tuple
    recommendations: tuple

    def to_dict(self):
        return asdict(self)


def generate_recommendations(*, side: str, target_qty: int, executed_qty: int,
                             fill_rate_pct: float, average_execution_price: Optional[float],
                             arrival_price: float, execution_cost: float,
                             opportunity_cost: float, quoted_spread_bps: Optional[float],
                             effective_spread_bps: Optional[float]) -> tuple:
    """Tạo gợi ý kỷ luật đặt lệnh từ TCA quan sát được, không phải lời khuyên chắc chắn."""
    recs = []
    s = _sign(side)

    if executed_qty == 0:
        recs.append({
            "priority": "cao",
            "title": "Tăng khả năng khớp thay vì chờ ở mức quá xa",
            "action": (
                "Dành phần lớn volume cho các lần gửi nhỏ hơn, bắt đầu gần/một mức trong "
                "best bid/ask thay vì đặt toàn bộ ở một mức xa."
            ),
            "reason": "Không có fill nào, trong khi opportunity cost phụ thuộc vào phần lệnh chưa khớp.",
        })
    elif fill_rate_pct < 80:
        recs.append({
            "priority": "cao",
            "title": "Cân nhắc tăng độ chủ động để giảm phần chưa khớp",
            "action": (
                "Chia lệnh thành nhiều slice và nâng dần mức giá giới hạn gần phía đối diện "
                "theo trần thời gian. Không gửi một khối lớn ngay lập tức."
            ),
            "reason": f"Fill rate chỉ khoảng {fill_rate_pct:.1f}% nên opportunity cost đang là rủi ro đáng chú ý.",
        })

    if average_execution_price is not None:
        adverse_exec = s * (average_execution_price - arrival_price)
        if adverse_exec > 0:
            adverse_bps = adverse_exec / arrival_price * 10_000
            if side.upper() == "BUY":
                recs.append({
                    "priority": "cao",
                    "title": "Giảm mức bám mua chủ động",
                    "action": (
                        "Với các slice mua tiếp theo, ưu tiên limit gần best bid/mid và tăng giá từ "
                        "từ từ thay vì chủ động mua ngay tại ask."
                    ),
                    "reason": f"Giá khớp TB cao hơn arrival khoảng {adverse_bps:.2f} bps.",
                })
            else:
                recs.append({
                    "priority": "cao",
                    "title": "Giảm mức bám bán chủ động",
                    "action": (
                        "Với các slice bán tiếp theo, ưu tiên limit gần best ask/mid và hạ giá từ "
                        "từ thay vì chủ động bán ngay tại bid."
                    ),
                    "reason": f"Giá khớp TB thấp hơn arrival khoảng {adverse_bps:.2f} bps.",
                })

    wide_bps = []
    if quoted_spread_bps is not None:
        wide_bps.append(("quoted spread", quoted_spread_bps))
    if effective_spread_bps is not None:
        wide_bps.append(("effective spread", effective_spread_bps))
    max_spread = max((abs(v) for _, v in wide_bps), default=0.0)
    if max_spread >= 30:
        recs.append({
            "priority": "cao",
            "title": "Hạn chế crossing toàn phần trong phiên thanh khoản thấp",
            "action": (
                "Đặt nhiều limit nhỏ theo từng lô, xem xét kích thước khoảng 10-25% khối lượng "
                "hiển thị tốt nhất, và dừng gia tăng chủ động khi spread lớn."
            ),
            "reason": f"Spread quan sát được có mức cao nhất khoảng {max_spread:.2f} bps.",
        })

    unfilled_qty = target_qty - executed_qty
    if unfilled_qty > 0 and opportunity_cost > 0:
        recs.append({
            "priority": "trung bình",
            "title": "Ưu tiên đúng phần khối lượng còn thiếu",
            "action": (
                "Theo dõi deadline còn lại, điều chỉnh kích thước slice và mức chủ động để cải "
                "thiện phần chưa khớp thay vì gửi lệnh quá lớn khi dòng giá chuyển bất lợi."
            ),
            "reason": f"Còn {unfilled_qty:,} cổ phiếu chưa khớp; opportunity cost dương trong kết quả.",
        })

    if not recs:
        recs.append({
            "priority": "trung bình",
            "title": "Duy trì chiến lược slice có kiểm soát",
            "action": (
                "Chia lệnh thành các slice đều, theo dõi fill rate, spread và mức giá theo từng phút "
                "trước khi tăng độ chủ động."
            ),
            "reason": "TCA hiện không cho thấy một điểm bất lợi vượt trội; dữ liệu vẫn cần được kiểm tra tiếp.",
        })

    return tuple(recs[:4])


def calculate_pretrade_estimate(*, side: str, target_qty: int, decision_price: float,
                                bid: Optional[float], ask: Optional[float],
                                fee_bps: float = 0.0) -> dict:
    """Ước tính trước giao dịch không cần fill hoặc neo_order_id."""
    s = _sign(side)
    if not isinstance(target_qty, int) or target_qty <= 0:
        raise ValueError("target_qty must be a positive integer")
    if decision_price <= 0:
        raise ValueError("decision_price must be positive")
    if bid is None or ask is None or bid <= 0 or ask < bid:
        return {
            "status": "unavailable",
            "reason": "Chưa có snapshot bid/ask hợp lệ để ước tính.",
            "slice_qty": None,
            "passive_limit": None,
            "aggressive_limit": None,
            "spread_bps": None,
            "estimated_cost_bps": None,
        }

    mid = (bid + ask) / 2
    spread_bps = (ask - bid) / mid * 10_000
    passive_limit = bid if side.upper() == "BUY" else ask
    aggressive_limit = ask if side.upper() == "BUY" else bid
    from_mid_passive = s * (passive_limit - mid) / mid * 10_000
    estimated_cost_bps = abs(from_mid_passive) + spread_bps / 2 + fee_bps
    slice_qty = max(100, int(round(target_qty / 6 / 100) * 100))
    slice_qty = min(slice_qty, target_qty)

    return {
        "status": "available",
        "mid": mid,
        "bid": bid,
        "ask": ask,
        "slice_qty": slice_qty,
        "passive_limit": passive_limit,
        "aggressive_limit": aggressive_limit,
        "spread_bps": spread_bps,
        "estimated_cost_bps": estimated_cost_bps,
        "reason": "Ước tính tham khảo dựa trên bid/ask mới nhất, chưa bao gồm tác động lệnh và mức khớp thực tế.",
    }


def _sign(side: str) -> int:
    if side.upper() == "BUY":
        return 1
    if side.upper() == "SELL":
        return -1
    raise ValueError("side must be BUY or SELL")


def calculate_tca(*, side: str, target_qty: int, decision_price: float,
                  arrival_price: float, evaluation_price: float,
                  fills: Iterable[Fill], quoted_bid: Optional[float] = None,
                  quoted_ask: Optional[float] = None,
                  market_vwap: Optional[float] = None) -> TCAResult:
    s = _sign(side)
    if not isinstance(target_qty, int) or target_qty <= 0:
        raise ValueError("target_qty must be a positive integer")
    for name, value in (("decision_price", decision_price),
                        ("arrival_price", arrival_price),
                        ("evaluation_price", evaluation_price)):
        if value is None or value <= 0:
            raise ValueError(f"{name} must be positive")

    fills = list(fills)
    for f in fills:
        if f.execution_qty <= 0 or f.execution_price <= 0:
            raise ValueError("fill quantity and price must be positive")
        if f.fees < 0:
            raise ValueError("fees cannot be negative")

    executed = sum(f.execution_qty for f in fills)
    if executed > target_qty:
        raise ValueError("executed quantity exceeds target quantity")
    unfilled = target_qty - executed
    fees = sum(f.fees for f in fills)
    value = sum(f.execution_qty * f.execution_price for f in fills)
    avg = value / executed if executed else None
    fill_rate = executed / target_qty * 100

    delay = s * target_qty * (arrival_price - decision_price)
    execution = s * sum(f.execution_qty * (f.execution_price - arrival_price)
                        for f in fills)
    opportunity = s * unfilled * (evaluation_price - arrival_price)
    explicit = fees
    total = delay + execution + opportunity + explicit
    bps = total / (target_qty * decision_price) * 10_000

    # Independent direct-formula reconciliation.
    direct = s * (
        sum(f.execution_qty * (f.execution_price - decision_price) for f in fills)
        + unfilled * (evaluation_price - decision_price)
    ) + fees
    if abs(direct - total) > 1e-6:
        raise ArithmeticError("IS decomposition does not reconcile")

    warnings = []
    quoted = None
    if quoted_bid is not None or quoted_ask is not None:
        if (quoted_bid is None or quoted_ask is None or quoted_bid <= 0
                or quoted_ask <= 0 or quoted_ask < quoted_bid):
            warnings.append("Quoted spread unavailable: invalid bid/ask.")
        else:
            mid = (quoted_bid + quoted_ask) / 2
            quoted = (quoted_ask - quoted_bid) / mid * 10_000

    eff_items = []
    for f in fills:
        if f.midpoint_at_fill and f.midpoint_at_fill > 0:
            metric = 2 * s * (f.execution_price - f.midpoint_at_fill) / f.midpoint_at_fill * 10_000
            eff_items.append((f.execution_qty, metric))
    effective = None
    if eff_items:
        effective = sum(q * x for q, x in eff_items) / sum(q for q, _ in eff_items)
    elif fills:
        warnings.append("Effective spread unavailable: missing valid midpoint-at-fill.")

    vwap_cost = None
    if market_vwap is not None and market_vwap > 0 and avg is not None:
        vwap_cost = s * (avg - market_vwap) / market_vwap * 10_000
    elif market_vwap is not None:
        warnings.append("VWAP cost unavailable: invalid VWAP or no fills.")

    if executed == 0:
        warnings.append("No fills: average execution price/effective spread unavailable.")
    if unfilled:
        warnings.append("Unfilled quantity included in opportunity cost.")

    recommendations = generate_recommendations(
        side=side,
        target_qty=target_qty,
        executed_qty=executed,
        fill_rate_pct=fill_rate,
        average_execution_price=avg,
        arrival_price=arrival_price,
        execution_cost=execution,
        opportunity_cost=opportunity,
        quoted_spread_bps=quoted,
        effective_spread_bps=effective,
    )
    return TCAResult(target_qty, executed, unfilled, fill_rate, avg, delay,
                     execution, opportunity, explicit, total, bps, quoted,
                     effective, vwap_cost, tuple(warnings), recommendations)
