"""Pipeline: envelope thô -> validate -> lưu. Envelope: {"stream": "stock"|"trading",
"received_at": ISO, "payload": {...}}."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from typing import Optional

from ..config import VN_TZ
from ..market_data import MarketObservation, parse_market_session
from .config import IngestConfig
from .models import OrderEvent, RejectedEvent
from .normalizers import DEFAULT_ORDER_MAP, get_path, normalize_order_event, normalize_snapshot, parse_time
from .store import IngestStore


class Ingestor:
    def __init__(self, store: IngestStore, cfg: Optional[IngestConfig] = None, log_all_stock_raw: bool = False):
        self.store, self.cfg = store, cfg or IngestConfig()
        self.log_all_stock_raw = log_all_stock_raw
        self.stats: Counter = Counter()
        self.flags: list = []   # cảnh báo chất lượng (vd. fill vượt target) để hiển thị/ghi báo cáo

    # ------------------------------------------------------------------ entry
    def ingest(self, env: dict) -> str:
        stream, payload = env.get("stream"), env.get("payload")
        recv = env.get("received_at")
        meta = env.get("meta") or {}
        if stream == "trading" and isinstance(payload, dict) and meta.get("streamId"):
            payload = {**payload, "_streamId": meta["streamId"], "_seq": meta.get("seq")}   # streamId duy nhất -> fill_id; seq -> kiểm định thứ tự
        if stream not in ("stock", "trading") or not isinstance(payload, dict):
            self.store.log_raw(str(stream), {"envelope": env}, "REJECTED", "bad_envelope")
            return self._count("REJECTED")
        try:
            status = self._stock(payload, recv) if stream == "stock" else self._order(payload, recv, None)
        except RejectedEvent as e:
            self.store.log_raw(stream, payload, "REJECTED", e.reason, recv)
            return self._count("REJECTED")
        return self._count(status)

    def reprocess_pending(self) -> int:
        """Chạy lại các sự kiện lệnh đang chờ gắn parent (sau khi link thủ công hoặc có parent mới)."""
        done = 0
        for row in self.store.pending_events():
            payload = json.loads(row["payload_json"])
            try:
                status = self._order(payload, row["received_at"], row["event_id"])
            except RejectedEvent as e:
                self.store.set_raw_status(row["event_id"], "REJECTED", e.reason)
                continue
            if status == "PROCESSED":
                done += 1
        return done

    # ---------------------------------------------------------------- streams
    def _stock(self, payload: dict, recv) -> str:
        c = self.cfg
        snap = normalize_snapshot(payload, c.stock_map, c.price_multiplier, recv, c.allow_receive_time)
        timestamp_path = c.stock_map.get("timestamp", "timestamp")
        data_timestamp = parse_time(get_path(payload, timestamp_path))
        received_at = parse_time(recv) or datetime.now(VN_TZ).replace(tzinfo=None)
        self.store.insert_market_observation(MarketObservation(
            symbol=snap.symbol,
            data_timestamp=data_timestamp,
            received_at=received_at,
            last_price=snap.last_price,
            bid_price=snap.bid_price_1 if data_timestamp else None,
            ask_price=snap.ask_price_1 if data_timestamp else None,
            open_price=None,
            high_price=None,
            low_price=None,
            volume=snap.total_volume,
            source="NEO",
            source_type="unknown",
            observation_kind="quote",
            data_quality_status="exchange_timestamped" if data_timestamp else "receive_time_only",
            market_session=parse_market_session(None, data_timestamp),
        ))
        if self.log_all_stock_raw:
            self.store.log_raw("stock", payload, "PROCESSED", ",".join(snap.flags) or None, recv)
        return "PROCESSED" if self.store.insert_snapshot(snap) else "DUPLICATE"

    def _order(self, payload: dict, recv, raw_id: Optional[int]) -> str:
        c = self.cfg
        mk = get_path(payload, {**DEFAULT_ORDER_MAP, **c.order_map}["market"])
        if mk is not None and str(mk).strip().lower() in c.ignored_markets:
            return "IGNORED"        # vd. lệnh phái sinh: ngoài phạm vi MVP, không lưu
        ev: OrderEvent = normalize_order_event(payload, c.order_map, c.status_map, c.side_map,
                                               c.price_multiplier, recv)
        parent = self.store.resolve_parent(ev, c.auto_link)
        if parent is None:
            if raw_id is None:
                self.store.log_raw("trading", payload, "PENDING_LINK", "no_unique_parent", recv)
            return "PENDING_LINK"
        cid = self.store.upsert_child(ev, parent)
        if ev.fill:
            f = ev.fill
            comm, tax, oth = f.commission, f.tax, f.other_fees
            if comm is None and tax is None and oth is None:   # không có phí trong payload -> dùng biểu phí cấu hình
                comm, tax, oth = c.fees.compute(ev.side, f.price * f.qty)
            self.store.insert_fill(f.fill_id, cid, f.time, f.price, f.qty, comm, tax, oth)
            target = self.store.get_parent(parent)["target_qty"]
            filled = self.store.filled_qty(parent)
            if filled > target:
                self._flag(f"{parent}: tổng khớp {filled:,.0f} vượt target {target:,.0f}")
        if ev.remain_qty is not None:   # đối chiếu độc lập: fill đã lưu phải khớp (qty - remainQty - cancelQty)
            expected = ev.order_qty - ev.remain_qty - (ev.cancel_qty or 0)
            actual = self.store.filled_qty_child(cid)
            if abs(actual - expected) > 1e-6:
                self._flag(f"{ev.neo_order_id}: fill đã lưu {actual:,.0f} khác qty-remainQty-cancelQty = {expected:,.0f}")
        if raw_id is not None:
            self.store.set_raw_status(raw_id, "PROCESSED")
        else:
            self.store.log_raw("trading", payload, "PROCESSED", None, recv)
        return "PROCESSED"

    def _flag(self, msg: str) -> None:
        if msg not in self.flags:
            self.flags.append(msg)

    def _count(self, status: str) -> str:
        self.stats[status] += 1
        return status
