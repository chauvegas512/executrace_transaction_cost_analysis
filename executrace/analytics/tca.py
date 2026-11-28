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

    def to_dict(self):
        return asdict(self)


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

    return TCAResult(target_qty, executed, unfilled, fill_rate, avg, delay,
                     execution, opportunity, explicit, total, bps, quoted,
                     effective, vwap_cost, tuple(warnings))
