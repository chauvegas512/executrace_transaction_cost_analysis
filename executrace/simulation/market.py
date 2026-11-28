"""Mô hình thị trường theo sự kiện: mỗi lần gọi next_state() sinh ĐÚNG MỘT trạng thái tiếp theo.
Engine chỉ nhìn thấy trạng thái hiện tại -> không thể dùng thông tin tương lai.
Số lần rút ngẫu nhiên mỗi bước là cố định, nên đường giá không phụ thuộc vào thời hạn đánh giá."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from .scenarios import LOT, Scenario, lot_floor, tick_size


@dataclass(frozen=True)
class MarketState:
    t: int                 # chỉ số phút (0 = 09:15)
    ts: datetime
    bid: int
    ask: int
    bid_vol: int
    ask_vol: int
    last: int
    minute_volume: int
    cum_volume: int
    cum_value: float

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2


class MarketModel:
    def __init__(self, sc: Scenario, start_price: float, seed: int, open_dt: datetime):
        self.sc, self.rng, self.open_dt = sc, random.Random(seed), open_dt
        self.mid = float(start_price)
        self.t = -1
        self.cum_volume, self.cum_value = 0, 0.0

    def _depth(self, mean: float, cv: float) -> int:
        x = mean * math.exp(self.rng.gauss(0, cv) - cv * cv / 2)
        return max(LOT, lot_floor(x))

    def next_state(self, impact_bps: float = 0.0) -> MarketState:
        sc, r = self.sc, self.rng
        self.t += 1
        z = r.gauss(0, 1)
        u_spread = r.random()
        bid_vol = self._depth(sc.depth_mean, sc.depth_cv)
        ask_vol = self._depth(sc.depth_mean, sc.depth_cv)
        vol = max(LOT, lot_floor(sc.minute_volume * math.exp(r.gauss(0, 0.4) - 0.08)))
        noise = r.gauss(0, 0.5)
        if self.t > 0:
            self.mid *= math.exp((sc.drift_bps + sc.vol_bps * z + impact_bps) / 1e4)
        tick = tick_size(self.mid)
        spread_ticks = sc.spread_ticks + (1 if u_spread < 0.10 else 0)
        bid = max(tick, int(math.floor((self.mid - spread_ticks * tick / 2) / tick)) * tick)
        ask = bid + spread_ticks * tick
        last = max(tick, int(round(self.mid * (1 + noise / 1e4) / tick)) * tick)
        self.cum_volume += vol
        self.cum_value += last * vol
        return MarketState(self.t, self.open_dt + timedelta(minutes=self.t), bid, ask, bid_vol, ask_vol, last,
                           vol, self.cum_volume, self.cum_value)
