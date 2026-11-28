"""6 kịch bản theo spec mục 7. Mọi tham số là GIẢ ĐỊNH mô phỏng (không hiệu chuẩn từ dữ liệu thị trường thật)."""
from __future__ import annotations

from dataclasses import dataclass

LOT = 100              # lô chẵn (giả định; lô lẻ không mô phỏng)
SESSION_MINUTES = 315  # 09:15 -> 14:30, coi như liên tục (bỏ qua nghỉ trưa; đơn giản hoá)


@dataclass(frozen=True)
class Scenario:
    key: str
    title: str
    start_prices: tuple      # giá khởi điểm chọn ngẫu nhiên trong tập này (VND)
    spread_ticks: int        # độ rộng spread (bước giá)
    depth_mean: int          # KL hiển thị trung bình ở giá tốt nhất (cp)
    depth_cv: float          # độ phân tán KL hiển thị
    drift_bps: float         # xu hướng giá mỗi phút (bps)
    vol_bps: float           # biến động giá mỗi phút (bps)
    minute_volume: int       # KL toàn thị trường trung bình mỗi phút (cp)
    target_range: tuple      # khoảng KL mục tiêu của parent order (cp)
    deadline_min: int        # thời hạn đánh giá (phút kể từ quyết định)
    n_slices: int            # chia parent thành bao nhiêu child
    start_delay_min: int     # độ trễ từ quyết định đến child đầu tiên (phút)
    limit_slack_ticks: int   # child đặt giá = giá bên đối diện ± slack bước giá
    take_ratio: float = 0.5          # tối đa lấy bao nhiêu % KL hiển thị mỗi lần
    participation_cap: float = 0.25  # tối đa % KL thị trường mỗi phút
    child_every_min: int = 5         # chu kỳ gửi child
    child_ttl_min: int = 3           # child tự huỷ sau số phút này
    impact_coeff_bps: float = 4.0    # dịch chuyển giá phút sau (bps) trên mỗi 100% tỷ lệ tham gia (mô phỏng, không phải ước lượng tác động thật)


SCENARIOS: tuple[Scenario, ...] = (
    Scenario("high_liquidity", "1. Thanh khoản cao / spread hẹp", (52_000, 85_000), 1, 150_000, 0.3, 0.0, 2.0,
             400_000, (30_000, 80_000), 120, 4, 1, 1),
    Scenario("low_liquidity", "2. Thanh khoản thấp / spread rộng", (27_000,), 4, 1_500, 0.5, 0.0, 4.0,
             15_000, (10_000, 20_000), 120, 5, 1, 1),
    Scenario("rising_market", "3. Thị trường tăng", (27_000,), 2, 60_000, 0.3, 1.5, 3.0,
             150_000, (30_000, 60_000), 120, 6, 2, 0),
    Scenario("falling_market", "4. Thị trường giảm", (27_000,), 2, 60_000, 0.3, -1.5, 3.0,
             150_000, (30_000, 60_000), 120, 6, 2, 0),
    Scenario("large_order", "5. Lệnh lớn so với KL thị trường", (27_000,), 2, 50_000, 0.3, 0.0, 3.0,
             40_000, (500_000, 800_000), 90, 8, 1, 1),
    Scenario("short_deadline", "6. Thời hạn ngắn / khớp một phần", (27_000,), 2, 40_000, 0.3, 0.0, 3.0,
             100_000, (80_000, 150_000), 12, 4, 1, 1),
)
SCENARIO_BY_KEY = {s.key: s for s in SCENARIOS}


def tick_size(price: float) -> int:
    """Bước giá (giả định theo bảng bước giá HOSE: <10.000: 10; 10.000-<50.000: 50; >=50.000: 100)."""
    return 10 if price < 10_000 else 50 if price < 50_000 else 100


def lot_floor(q: float) -> int:
    return int(q // LOT) * LOT


def lot_ceil(q: float) -> int:
    return int(-(-q // LOT)) * LOT
