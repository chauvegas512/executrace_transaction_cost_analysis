"""Nguồn thông điệp. Mọi nguồn trả về async iterator các envelope
{"stream": "stock"|"trading", "received_at": ISO giờ VN, "payload": dict, "meta": {streamId, seq}}."""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import AsyncIterator, Iterable, Optional

from .config import VN_TZ, NeoCredentials, NeoEndpoints
from .protocol import (SeqTracker, build_heartbeat, build_stock_auth, build_subscribe, build_trading_auth,
                       classify_stock_message, classify_trading_message)

log = logging.getLogger("executrace.neo")


def _now() -> str:
    return datetime.now(VN_TZ).replace(tzinfo=None).isoformat(timespec="milliseconds")


class JsonlReplaySource:
    """Phát lại file JSONL đã ghi (test offline, tái lập kết quả, không cần credentials)."""

    def __init__(self, path: str):
        self.path = path

    async def messages(self) -> AsyncIterator[dict]:
        with open(self.path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    yield json.loads(line)


class Recorder:
    """Bọc một source, ghi nguyên văn envelope ra JSONL (chỉ những gì source đã cho qua bộ lọc)."""

    def __init__(self, inner, out_path: str):
        self.inner, self.out_path = inner, out_path

    async def messages(self) -> AsyncIterator[dict]:
        with open(self.out_path, "a", encoding="utf-8") as fh:
            async for env in self.inner.messages():
                fh.write(json.dumps(env, ensure_ascii=False, default=str) + "\n")
                fh.flush()
                yield env


class NeoWsSource:
    """Kết nối trực tiếp theo giao thức trong tài liệu NEO OpenAPI (không qua SDK; cần `websockets`, `httpx`).

    Luồng: POST /auth/token (username+password) -> mở WebSocket -> gửi auth -> (stock) gửi sub stockInfo.
    Trading stream tự đẩy dữ liệu sau auth; client gửi heartbeat để server replay message thiếu.
    Stock socket stays connected and records only messages actually sent by NEO; post-market delivery is unverified.
    Chỉ cho qua: stockInfo và order_status. Mọi message khác (OTP, số dư, thông tin cá nhân...) bị bỏ ngay.

    CHƯA kiểm thử với server thật. Điểm cần xác nhận lần chạy đầu: định dạng message stockInfo (bọc hay không),
    kiểu auth của trading stream, chu kỳ heartbeat (tài liệu không nêu; mặc định 10s)."""

    def __init__(self, creds: NeoCredentials, symbols: Iterable[str], endpoints: Optional[NeoEndpoints] = None,
                 heartbeat_s: float = 10.0, trading_auth_style: str = "object",
                 include_market: bool = True, include_trading: bool = True):
        self.creds, self.symbols = creds, [s.strip().upper() for s in symbols if s.strip()]
        self.endpoints = endpoints or NeoEndpoints()
        self.heartbeat_s, self.style = heartbeat_s, trading_auth_style
        self.include_market, self.include_trading = include_market, include_trading
        self.tracker = SeqTracker()
        self.dropped = 0   # số message bị lọc (không lưu nội dung)

    async def _token(self) -> str:
        import httpx
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(self.endpoints.token_url,
                                  json={"username": self.creds.username, "password": self.creds.password})
        try:
            js = r.json()
        except ValueError:
            raise RuntimeError(f"Đăng nhập NEO: phản hồi không phải JSON (HTTP {r.status_code})") from None
        data = js.get("data") or {}
        if js.get("status") != 1 or not data.get("access_token"):
            raise RuntimeError(f"Đăng nhập NEO thất bại: {js.get('code')} {js.get('message')}")
        return data["access_token"]

    async def _stock_loop(self, q: asyncio.Queue) -> None:
        import websockets
        backoff = 1.0
        while True:
            try:
                token = await self._token()
                async with websockets.connect(self.endpoints.stock_stream_url) as ws:
                    await ws.send(json.dumps(build_stock_auth(token)))
                    subscribed = False
                    async for msg in ws:
                        raw = json.loads(msg)
                        kind, payload = classify_stock_message(raw)
                        if not subscribed:
                            if kind == "auth":
                                if raw.get("status") != "success":
                                    raise RuntimeError("Xác thực stock stream thất bại")
                                await ws.send(json.dumps(build_subscribe("stockInfo", self.symbols)))
                                subscribed, backoff = True, 1.0
                            continue
                        if kind == "stockInfo":
                            await q.put({"stream": "stock", "received_at": _now(), "payload": payload, "meta": {}})
                        else:
                            self.dropped += 1
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("stock stream lỗi (%s): %s — thử lại sau %.0fs", type(e).__name__, e, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60.0)

    async def _heartbeat(self, ws) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_s)
            await ws.send(json.dumps(build_heartbeat(self.tracker)))

    async def _trading_loop(self, q: asyncio.Queue) -> None:
        import websockets
        backoff = 1.0
        while True:
            hb = None
            try:
                token = await self._token()
                async with websockets.connect(self.endpoints.trading_stream_url) as ws:
                    # Phải auth trong 5 giây sau khi kết nối
                    await ws.send(json.dumps(build_trading_auth(token, self.tracker, self.style)))
                    async for msg in ws:
                        raw = json.loads(msg)
                        kind, data, meta = classify_trading_message(raw)
                        if kind == "auth":
                            if raw.get("status") != "success":
                                self.style = "string" if self.style == "object" else "object"  # tài liệu mâu thuẫn: thử kiểu còn lại
                                raise RuntimeError("Xác thực trading stream thất bại")
                            hb, backoff = asyncio.create_task(self._heartbeat(ws)), 1.0
                            continue
                        self.tracker.observe(meta.get("seq"))   # seq dùng chung mọi loại message
                        if kind == "order":
                            await q.put({"stream": "trading", "received_at": _now(), "payload": data, "meta": meta})
                        else:
                            self.dropped += 1
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("trading stream lỗi (%s): %s — thử lại sau %.0fs", type(e).__name__, e, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60.0)
            finally:
                if hb:
                    hb.cancel()

    async def messages(self) -> AsyncIterator[dict]:
        q: asyncio.Queue = asyncio.Queue()
        tasks = []
        if self.include_market and self.symbols:
            tasks.append(asyncio.create_task(self._stock_loop(q)))
        if self.include_trading:
            tasks.append(asyncio.create_task(self._trading_loop(q)))
        try:
            while True:
                yield await q.get()
        finally:
            for t in tasks:
                t.cancel()
