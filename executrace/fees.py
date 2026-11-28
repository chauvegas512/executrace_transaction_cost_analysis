from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FeeSchedule:
    """Phí/thuế là GIẢ ĐỊNH cấu hình, không phải dữ liệu NEO (mặc định 0). Dùng khi payload không có phí
    và trong mô phỏng. Tỷ lệ là phân số của giá trị khớp (0.0015 = 0,15%)."""
    commission_rate: float = 0.0
    sell_tax_rate: float = 0.0
    other_fee_rate: float = 0.0

    def compute(self, side: str, notional: float) -> tuple[float, float, float]:
        tax = self.sell_tax_rate * notional if side == "SELL" else 0.0
        return self.commission_rate * notional, tax, self.other_fee_rate * notional
