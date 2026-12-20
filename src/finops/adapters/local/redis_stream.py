"""Local event ledger outbox adapters: Redis Streams and in-memory queue."""

from __future__ import annotations

import json
from collections import deque
from datetime import datetime
from typing import Any, Protocol

from finops.domain.models import LedgerEvent, LedgerEventType


def serialize_ledger_event(event: LedgerEvent) -> str:
    """Serialize a LedgerEvent into a deterministic JSON string."""
    return json.dumps(
        {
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


def deserialize_ledger_event(raw: str) -> LedgerEvent:
    """Reconstruct a LedgerEvent from a serialized JSON string."""
    data = json.loads(raw)
    return LedgerEvent(
        event_id=str(data["event_id"]),
        event_type=LedgerEventType(str(data["event_type"])),
        event_ts=datetime.fromisoformat(str(data["event_ts"])),
        request_id=str(data["request_id"]),
        tenant_id=str(data["tenant_id"]),
        feature_tag=str(data["feature_tag"]),
        payload=dict(data.get("payload", {})),
    )


class _RedisStreamClient(Protocol):
    async def xadd(
        self,
        name: str,
        fields: dict[str, str],
        *,
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> Any: ...

    async def xread(
        self,
        streams: dict[str, str],
        *,
        count: int | None = None,
        block: int | None = None,
    ) -> list[Any]: ...

    async def xlen(self, name: str) -> int: ...


class RedisStreamLedgerPublisher:
    """Publishes and reads LedgerEvents from Redis Streams (`finops:ledger:events`)."""

    backend_name: str = "redis_stream"

    def __init__(
        self,
        redis_client: _RedisStreamClient,
        *,
        stream_key: str = "finops:ledger:events",
        max_len: int = 100_000,
    ) -> None:
        self._redis = redis_client
        self._stream_key = stream_key
        self._max_len = max_len
        self._last_id: str = "0-0"

    async def publish(self, event: LedgerEvent) -> None:
        serialized = serialize_ledger_event(event)
        await self._redis.xadd(
            self._stream_key,
            {"event_id": event.event_id, "data": serialized},
            maxlen=self._max_len,
            approximate=True,
        )

    async def pop_batch(self, max_items: int) -> list[LedgerEvent]:
        rows = await self._redis.xread(
            {self._stream_key: self._last_id},
            count=max_items,
            block=0,
        )
        events: list[LedgerEvent] = []
        for _stream_name, entries in rows:
            for entry_id, fields in entries:
                self._last_id = (
                    entry_id.decode("utf-8") if isinstance(entry_id, bytes) else str(entry_id)
                )
                raw_data = fields.get("data") or fields.get(b"data")
                if isinstance(raw_data, bytes):
                    raw_data = raw_data.decode("utf-8")
                if isinstance(raw_data, str):
                    events.append(deserialize_ledger_event(raw_data))
        return events

    async def pending_count(self) -> int:
        return int(await self._redis.xlen(self._stream_key))


class InMemoryEventLedgerQueue:
    """In-memory bounded async outbox queue for tests, benchmarks, and $0 offline demos."""

    backend_name: str = "memory"

    def __init__(self, *, max_size: int = 50_000, fail_on_publish: bool = False) -> None:
        self._queue: deque[LedgerEvent] = deque()
        self._max_size = max_size
        self.fail_on_publish = fail_on_publish

    async def publish(self, event: LedgerEvent) -> None:
        if self.fail_on_publish:
            raise RuntimeError("Simulated ledger outbox failure")
        if len(self._queue) >= self._max_size:
            raise RuntimeError("In-memory ledger outbox capacity exceeded")
        self._queue.append(event)

    async def pop_batch(self, max_items: int) -> list[LedgerEvent]:
        batch: list[LedgerEvent] = []
        while self._queue and len(batch) < max_items:
            batch.append(self._queue.popleft())
        return batch

    async def pending_count(self) -> int:
        return len(self._queue)
