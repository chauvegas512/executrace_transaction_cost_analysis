"""Provider-neutral market observation records and historical CSV adapter."""
from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Protocol, TextIO

from .config import VN_TZ
from .neo.normalizers import parse_time, to_float


@dataclass(frozen=True)
class MarketObservation:
    symbol: str
    data_timestamp: datetime | None
    received_at: datetime
    last_price: float | None
    bid_price: float | None
    ask_price: float | None
    open_price: float | None
    high_price: float | None
    low_price: float | None
    volume: float | None
    source: str
    source_type: str
    observation_kind: str
    data_quality_status: str
    market_session: str = "unknown"

    @property
    def effective_time(self) -> datetime:
        return self.data_timestamp or self.received_at


class MarketDataAdapter(Protocol):
    def read(self, file: TextIO, source: str, source_type: str) -> Iterable[MarketObservation]:
        """Normalize provider data without coupling it to the TCA engine."""


def parse_market_session(value: str | None, data_timestamp: datetime | None) -> str:
    session = (value or "").strip().lower()
    if session in {"opening_auction", "closing_auction"}:
        return "auction"
    if session == "regular_trading":
        return "regular"
    allowed = {"regular", "auction", "after_hours", "non_trading_day"}
    if session in allowed:
        return session
    if data_timestamp is not None and data_timestamp.weekday() >= 5:
        return "non_trading_day"
    return "unknown"


class CsvOHLCVAdapter:
    """Read provider-exported OHLCV CSV with symbol,timestamp,close columns.

    Optional columns: open,high,low,volume,bid,ask,market_session.
    Date-only timestamps represent daily bars; no quote is inferred from close.
    """

    _ALIASES = {
        "date": "timestamp",
        "datetime": "timestamp",
        "time": "timestamp",
        "close_price": "close",
        "last_price": "close",
        "bid_price": "bid",
        "ask_price": "ask",
    }

    def read(self, file: TextIO, source: str, source_type: str) -> list[MarketObservation]:
        if not source.strip():
            raise ValueError("Nguồn dữ liệu không được để trống.")
        if source_type not in {"real", "delayed", "simulated", "unknown"}:
            raise ValueError("source_type phải là real, delayed, simulated hoặc unknown.")

        reader = csv.DictReader(file)
        if reader.fieldnames is None:
            raise ValueError("CSV không có header.")
        normalized = {
            name: self._ALIASES.get(name.strip().lower().replace(" ", "_"),
                                    name.strip().lower().replace(" ", "_"))
            for name in reader.fieldnames
        }
        if not {"symbol", "timestamp", "close"}.issubset(normalized.values()):
            raise ValueError("CSV cần các cột symbol,timestamp,close (hoặc Date,Close).")

        received_at = datetime.now(VN_TZ).replace(tzinfo=None)
        observations = []
        for line_no, row in enumerate(reader, start=2):
            values = {normalized[key]: value for key, value in row.items() if key in normalized}
            symbol = (values.get("symbol") or "").strip().upper()
            timestamp_raw = (values.get("timestamp") or "").strip()
            timestamp = parse_time(timestamp_raw)
            close = to_float(values.get("close"))
            if not symbol or timestamp is None or close is None or close <= 0:
                raise ValueError(f"CSV dòng {line_no}: symbol, timestamp hoặc close không hợp lệ.")

            ohlc = {name: to_float(values.get(name)) for name in ("open", "high", "low")}
            volume = to_float(values.get("volume"))
            if any(value is not None and value <= 0 for value in ohlc.values()):
                raise ValueError(f"CSV dòng {line_no}: OHLC phải dương.")
            if ohlc["high"] is not None and ohlc["low"] is not None and ohlc["high"] < ohlc["low"]:
                raise ValueError(f"CSV dòng {line_no}: high nhỏ hơn low.")
            if volume is not None and volume < 0:
                raise ValueError(f"CSV dòng {line_no}: volume không được âm.")

            bid, ask = to_float(values.get("bid")), to_float(values.get("ask"))
            quality = "provider_timestamped"
            if (bid is None) != (ask is None) or (bid is not None and (bid <= 0 or ask <= 0 or ask < bid)):
                bid = ask = None
                quality = "invalid_quote"

            kind = "daily_ohlcv" if len(timestamp_raw) <= 10 else "intraday_ohlcv"
            observations.append(MarketObservation(
                symbol=symbol,
                data_timestamp=timestamp,
                received_at=received_at,
                last_price=close,
                bid_price=bid,
                ask_price=ask,
                open_price=ohlc["open"],
                high_price=ohlc["high"],
                low_price=ohlc["low"],
                volume=volume,
                source=source.strip(),
                source_type=source_type,
                observation_kind=kind,
                data_quality_status=quality,
                market_session=parse_market_session(values.get("market_session"), timestamp),
            ))
        return observations


def observation_id(record: MarketObservation) -> str:
    key = "|".join(str(value) for value in (
        record.source, record.symbol, record.data_timestamp or record.received_at,
        record.observation_kind, record.last_price, record.bid_price, record.ask_price,
        record.open_price, record.high_price, record.low_price, record.volume,
    ))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def as_iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="microseconds") if value is not None else None
