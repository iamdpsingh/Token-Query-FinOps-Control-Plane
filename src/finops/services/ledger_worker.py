"""Async FinOps ledger publisher wrapper (with spillover) and batched warehouse worker."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Protocol

from finops.domain.models import LedgerEvent, LedgerEventType
from finops.ports.interfaces import EventLedgerPublisher, WarehouseClient
from finops.telemetry.logging import EntryPoint, bind_run_logger
from finops.telemetry.metrics import FinOpsMetrics


class LedgerBatchSource(Protocol):
    backend_name: str

    async def pop_batch(self, max_items: int) -> list[LedgerEvent]: ...

    async def pending_count(self) -> int: ...


def encode_spillover_line(event: LedgerEvent) -> str:
    """Encode an event as a single-line JSON spillover record for lossless replay."""
    return json.dumps(
        {
            "spillover": True,
            "event_id": event.event_id,
            "event_type": str(event.event_type),
            "event_ts": event.event_ts.isoformat(),
            "request_id": event.request_id,
            "tenant_id": event.tenant_id,
            "feature_tag": event.feature_tag,
            "payload": event.payload,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def replay_spillover_lines(lines: list[str]) -> list[LedgerEvent]:
    """Parse structured JSON spillover log lines back into LedgerEvent instances."""
    events: list[LedgerEvent] = []
    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        data = json.loads(stripped)
        if not data.get("spillover"):
            continue
        events.append(
            LedgerEvent(
                event_id=str(data["event_id"]),
                event_type=LedgerEventType(str(data["event_type"])),
                event_ts=datetime.fromisoformat(str(data["event_ts"])),
                request_id=str(data["request_id"]),
                tenant_id=str(data["tenant_id"]),
                feature_tag=str(data["feature_tag"]),
                payload=dict(data.get("payload", {})),
            )
        )
    return events


class ResilientLedgerPublisher:
    """Publishes to primary outbox and falls back to structured spillover logs on outage."""

    def __init__(
        self,
        *,
        primary: EventLedgerPublisher,
        metrics: FinOpsMetrics | None = None,
    ) -> None:
        self._primary = primary
        self._metrics = metrics
        self.spillover_buffer: list[str] = []

    async def publish(self, event: LedgerEvent) -> None:
        try:
            await self._primary.publish(event)
        except Exception as exc:
            line = encode_spillover_line(event)
            self.spillover_buffer.append(line)
            log = bind_run_logger(
                entry_point=EntryPoint.LEDGER_WORKER,
                request_id=event.request_id,
                tenant_id=event.tenant_id,
            )
            log.warning(
                "ledger_outbox_spillover",
                event_id=event.event_id,
                reason=type(exc).__name__,
                spillover_record=line,
            )
            if self._metrics is not None:
                self._metrics.ledger_spillover.labels(reason=type(exc).__name__).inc()


class LedgerWorker:
    """Drains outbox batches and writes idempotently to the configured WarehouseClient."""

    def __init__(
        self,
        *,
        source: LedgerBatchSource,
        warehouse: WarehouseClient,
        metrics: FinOpsMetrics | None = None,
        batch_size: int = 200,
        flush_interval_s: float = 1.0,
    ) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        self._source = source
        self._warehouse = warehouse
        self._metrics = metrics
        self._batch_size = batch_size
        self._flush_interval_s = flush_interval_s
        self._stop_event = asyncio.Event()

    async def flush_once(self) -> int:
        """Pop up to batch_size events and write them idempotently to the warehouse."""
        events = await self._source.pop_batch(self._batch_size)
        written = 0
        if events:
            written = await self._warehouse.write_ledger_batch(events)
        if self._metrics is not None:
            lag = await self._source.pending_count()
            self._metrics.ledger_outbox_lag.labels(backend=self._source.backend_name).set(lag)
        return written

    async def drain_all(self) -> int:
        """Flush all currently queued outbox events in batches until empty."""
        total = 0
        while True:
            events = await self._source.pop_batch(self._batch_size)
            if not events:
                break
            total += await self._warehouse.write_ledger_batch(events)
        if self._metrics is not None:
            lag = await self._source.pending_count()
            self._metrics.ledger_outbox_lag.labels(backend=self._source.backend_name).set(lag)
        return total

    async def run_forever(self) -> None:
        """Background loop draining ledger batches until stop() is called."""
        self._stop_event.clear()
        while not self._stop_event.is_set():
            await self.flush_once()
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._flush_interval_s)
            except TimeoutError:
                continue

    def stop(self) -> None:
        self._stop_event.set()
