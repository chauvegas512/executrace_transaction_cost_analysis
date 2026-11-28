from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional


class RejectedEvent(Exception):
    """Sự kiện không hợp lệ; `reason` được ghi vào neo_raw_events."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class SnapshotRecord:
    snapshot_id: str
    symbol: str
    timestamp: datetime            # giờ Việt Nam, naive
    bid_price_1: Optional[float]
    bid_volume_1: Optional[float]
    ask_price_1: Optional[float]
    ask_volume_1: Optional[float]
    last_price: Optional[float]
    total_volume: Optional[float]
    total_value: Optional[float]
    flags: tuple = ()


@dataclass(frozen=True)
class FillPart:
    fill_id: str
    time: datetime
    price: float
    qty: float
    commission: Optional[float] = None
    tax: Optional[float] = None
    other_fees: Optional[float] = None


@dataclass(frozen=True)
class OrderEvent:
    neo_order_id: str
    account_id: Optional[str]
    symbol: str
    side: str                      # BUY | SELL
    order_type: Optional[str]
    order_qty: float
    limit_price: Optional[float]
    submit_time: Optional[datetime]
    update_time: datetime
    status: str
    fill: Optional[FillPart] = None
    remain_qty: Optional[float] = None
    cancel_qty: Optional[float] = None
