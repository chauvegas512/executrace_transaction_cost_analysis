"""Logic giao thức NEO WebSocket thuần (không mạng) để test được: tạo message, theo dõi seq, phân loại message.
Mọi message không phải dữ liệu cần dùng bị loại NGAY (OTP, thông tin cá nhân, số dư...) trước khi ghi log/record."""
from __future__ import annotations

from typing import Any, Optional


class SeqTracker:
    """Theo dõi seq của Trading Stream để gửi heartbeat/auth reconnect (replay message bị thiếu).
    seq dùng chung cho MỌI loại message nên phải observe() trước khi lọc."""

    MAX_MISSING = 500  # theo tài liệu: missingSeqs tối đa 500

    def __init__(self) -> None:
        self.last_synced = 0
        self.max_received = 0
        self._seen: set[int] = set()
        self._started = False

    def observe(self, seq: Any) -> None:
        if isinstance(seq, bool) or not isinstance(seq, int) or seq <= 0:
            return
        if not self._started:           # kết nối mới: lấy mốc từ message đầu tiên, không xin replay lịch sử cũ
            self.last_synced, self._started = seq - 1, True
        self.max_received = max(self.max_received, seq)
        if seq <= self.last_synced:
            return
        self._seen.add(seq)
        while self.last_synced + 1 in self._seen:
            self.last_synced += 1
            self._seen.discard(self.last_synced)

    def missing(self) -> list[int]:
        out: list[int] = []
        s = self.last_synced + 1
        while s < self.max_received and len(out) < self.MAX_MISSING:
            if s not in self._seen:
                out.append(s)
            s += 1
        return out


def build_stock_auth(token: str) -> dict:
    return {"action": "auth", "data": token}


def build_trading_auth(token: str, tracker: Optional[SeqTracker] = None, style: str = "object") -> dict:
    """Tài liệu 6.3: data là object {token,...}; tài liệu 6.1: data là chuỗi token. Hai nơi mâu thuẫn nên hỗ trợ cả hai."""
    if style == "string":
        return {"action": "auth", "data": token}
    data: dict = {"token": token}
    if tracker is not None and tracker.max_received > 0:   # reconnect: kèm thông tin đồng bộ
        data["lastSyncedSeq"] = tracker.last_synced
        data["missingSeqs"] = tracker.missing()
    return {"action": "auth", "data": data}


def build_subscribe(channel: str, symbols: list[str]) -> dict:
    return {"type": "sub", "channel": channel, "listId": [s.upper() for s in symbols]}


def build_heartbeat(tracker: SeqTracker) -> dict:
    return {"action": "heartbeat", "data": {"lastSyncedSeq": tracker.last_synced,
                                            "missingSeqs": tracker.missing(),
                                            "maxReceivedSeq": tracker.max_received}}


def classify_stock_message(raw: Any) -> tuple[str, Optional[dict]]:
    """-> ("auth"|"stockInfo"|"other", payload). Chưa rõ message có bọc {channel,data} hay không: xử lý cả hai."""
    if not isinstance(raw, dict):
        return "other", None
    if raw.get("type") == "auth":
        return "auth", raw
    payload = raw
    if isinstance(raw.get("data"), dict) and ("channel" in raw or "type" in raw):
        payload = raw["data"]
    if "symbol" in payload and any(k in payload for k in ("bidPrice1", "askPrice1", "closePrice")):
        return "stockInfo", payload
    return "other", None


def classify_trading_message(raw: Any) -> tuple[str, Optional[dict], dict]:
    """-> (kind, data, meta). Chỉ "order_status" được giữ; mọi loại khác trả ("other", None, ...)."""
    if not isinstance(raw, dict):
        return "other", None, {}
    if raw.get("type") == "auth":
        return "auth", raw, {}
    meta = {"streamId": raw.get("streamId"), "seq": raw.get("seq")}
    if raw.get("type") == "order_status" and isinstance(raw.get("data"), dict):
        return "order", raw["data"], meta
    return "other", None, meta
