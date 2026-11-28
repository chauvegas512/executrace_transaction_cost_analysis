"""Cấu hình NEO theo tài liệu NEO OpenAPI (mục 1.1, 6.1-6.3) và cấu hình PROD của NeoInvestSDK 0.2.5.
Credentials CHỈ đọc từ biến môi trường, không ghi vào code/log."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import timedelta, timezone

from .. import config as _root_config  # noqa: F401  (nạp file .env ở thư mục gốc dự án)
from ..fees import FeeSchedule

from ..config import VN_TZ  # noqa: F401  (UTC+7, dùng offset cố định, không cần tzdata)


@dataclass(frozen=True)
class NeoEndpoints:
    # Tài liệu 6.1/6.2 ghi ws:// cho stock stream, 6.3 ghi wss:// cho trading stream; SDK PROD dùng wss://.
    # Mặc định wss:// (mã hoá token). Nếu kết nối lỗi, thử ws:// bằng biến môi trường NEO_STOCK_WS / NEO_TRADING_WS.
    token_url: str = "https://external.vpbanks.com.vn/auth/token"
    stock_stream_url: str = field(default_factory=lambda: os.environ.get(
        "NEO_STOCK_WS", "wss://neoapi.vpbanks.com.vn/stock-stream/broker"))
    trading_stream_url: str = field(default_factory=lambda: os.environ.get(
        "NEO_TRADING_WS", "wss://neoapi.vpbanks.com.vn/trading-stream/broker"))


@dataclass(frozen=True, repr=False)
class NeoCredentials:
    """username = số lưu ký (vd 116C000001). Stream chỉ cần username + password; PIN dành cho đặt lệnh."""
    username: str
    password: str

    def __repr__(self) -> str:  # không để lộ secret trong log/traceback
        return "NeoCredentials(***)"

    @classmethod
    def from_env(cls) -> "NeoCredentials":
        try:
            return cls(os.environ["NEO_USERNAME"], os.environ["NEO_PASSWORD"])
        except KeyError as e:
            raise RuntimeError(f"Thiếu biến môi trường {e.args[0]} (cần NEO_USERNAME, NEO_PASSWORD)") from None


@dataclass
class IngestConfig:
    # Ánh xạ field nội bộ -> đường dẫn trong payload NEO ("a.b.c", danh sách đường dẫn, hoặc None = tắt).
    # Mặc định rỗng = identity (dùng cho test). Dùng neo_ingest_config() cho dữ liệu NEO thật.
    stock_map: dict = field(default_factory=dict)
    order_map: dict = field(default_factory=dict)
    status_map: dict = field(default_factory=dict)
    side_map: dict = field(default_factory=dict)
    price_multiplier: float = 1.0
    allow_receive_time: bool = False
    auto_link: bool = False
    ignored_markets: set = field(default_factory=set)   # market (chữ thường) bỏ qua, vd {"derivatives"}
    fees: FeeSchedule = field(default_factory=FeeSchedule)


# stockInfo (tài liệu 6.2): KHÔNG có trường thời gian -> dùng giờ nhận (có độ trễ mạng, ghi nhận trong flags).
NEO_STOCK_MAP = {
    "symbol": "symbol", "timestamp": None,
    "bid_price_1": "bidPrice1", "bid_volume_1": "bidVol1",
    "ask_price_1": "askPrice1", "ask_volume_1": "askVol1",
    "last_price": "closePrice",
    "total_volume": "totalTradingVolume", "total_value": "totalTradingValue",
}

# order_status (tài liệu 6.3). Không có exec id -> dùng streamId của envelope làm fill_id (đưa vào payload là "_streamId").
# account_id tắt: accountId của NEO là tiểu khoản, khác account_id do người dùng nhập ở parent order.
NEO_ORDER_MAP = {
    "neo_order_id": "orderId", "account_id": None, "symbol": "symbol", "side": "side",
    "order_type": "priceType", "order_qty": "qty", "limit_price": "price",
    "submit_time": "createdAt",
    "update_time": ["txTime", "modifiedDate", "createdAt"],
    "status": "orderStatus",
    "exec_id": "_streamId", "fill_time": ["txTime", "modifiedDate"],
    "fill_price": "lastPrice", "fill_qty": "lastQty",
    "commission": None, "tax": None, "other_fees": None,
    "remain_qty": "remainQty", "cancel_qty": "cancelQty", "market": "market",
}


def neo_ingest_config(auto_link: bool = False, fees: FeeSchedule | None = None) -> IngestConfig:
    return IngestConfig(stock_map=dict(NEO_STOCK_MAP), order_map=dict(NEO_ORDER_MAP),
                        price_multiplier=1.0,          # mẫu stockInfo: giá theo VND (HPG 29750), không phải nghìn đồng
                        allow_receive_time=True, auto_link=auto_link,
                        ignored_markets={"derivatives"}, fees=fees or FeeSchedule())
