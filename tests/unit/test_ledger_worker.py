"""Unit tests for async ledger worker, Redis Streams, Pub/Sub, and spillover replay."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from finops.adapters.gcp.pubsub_ledger import PubSubLedgerPublisher
from finops.adapters.local.redis_stream import (
    InMemoryEventLedgerQueue,
    RedisStreamLedgerPublisher,
    deserialize_ledger_event,
    serialize_ledger_event,
)
from finops.domain.models import (
    LedgerEvent,
    LedgerEventType,
    SqlEstimate,
    SqlExecutionResult,
)
from finops.services.ledger_worker import (
    LedgerWorker,
    ResilientLedgerPublisher,
    replay_spillover_lines,
)
from finops.telemetry.metrics import FinOpsMetrics


class _IdempotentMemoryWarehouse:
    dialect: str = "duckdb"

    def __init__(self) -> None:
        self.events_by_id: dict[str, LedgerEvent] = {}

    async def estimate_query(self, *, sql: str, dialect: str) -> SqlEstimate:
        return SqlEstimate(estimated_bytes=0, billable_bytes=0, estimated_micro_usd=0)

    async def execute_readonly(
        self, *, sql: str, dialect: str, max_rows: int = 1000
    ) -> SqlExecutionResult:
        return SqlExecutionResult(
            columns=(), rows=(), row_count=0, actual_bytes=0, actual_micro_usd=0
        )

    async def write_ledger_batch(self, events: list[LedgerEvent]) -> int:
        inserted = 0
        for ev in events:
            if ev.event_id not in self.events_by_id:
                self.events_by_id[ev.event_id] = ev
                inserted += 1
        return inserted


class _FakeRedisStream:
    def __init__(self) -> None:
        self.entries: list[tuple[str, dict[str, str]]] = []
        self._seq = 0

    async def xadd(
        self,
        name: str,
        fields: dict[str, str],
        *,
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str:
        self._seq += 1
        entry_id = f"{self._seq}-0"
        self.entries.append((entry_id, dict(fields)))
        return entry_id

    async def xread(
        self,
        streams: dict[str, str],
        *,
        count: int | None = None,
        block: int | None = None,
    ) -> list[Any]:
        stream_key, last_id = next(iter(streams.items()))
        last_seq = int(last_id.split("-")[0])
        matched = [(eid, flds) for eid, flds in self.entries if int(eid.split("-")[0]) > last_seq]
        if count is not None:
            matched = matched[:count]
        return [(stream_key, matched)] if matched else []

    async def xlen(self, name: str) -> int:
        return len(self.entries)


class _FakePubSubFuture:
    def result(self, timeout: float | None = None) -> str:
        return "msg-123"


class _FakePubSubClient:
    def __init__(self) -> None:
        self.published: list[tuple[str, bytes, dict[str, str]]] = []

    def topic_path(self, project: str, topic: str) -> str:
        return f"projects/{project}/topics/{topic}"

    def publish(self, topic: str, data: bytes, **attrs: str) -> _FakePubSubFuture:
        self.published.append((topic, data, attrs))
        return _FakePubSubFuture()


def _make_event(idx: int) -> LedgerEvent:
    return LedgerEvent(
        event_id=f"evt-{idx}",
        event_type=LedgerEventType.LLM_REQUEST,
        event_ts=datetime(2026, 12, 1, 12, 0, idx % 60, tzinfo=UTC),
        request_id=f"req-{idx}",
        tenant_id="tenant_a",
        feature_tag="support_chat",
        payload={"cost_micro_usd": 450, "baseline_micro_usd": 2000},
    )


@pytest.mark.asyncio
async def test_ledger_worker_drains_batches_and_deduplicates_redeliveries() -> None:
    queue = InMemoryEventLedgerQueue()
    warehouse = _IdempotentMemoryWarehouse()
    metrics = FinOpsMetrics()
    worker = LedgerWorker(source=queue, warehouse=warehouse, metrics=metrics, batch_size=3)

    events = [_make_event(i) for i in range(5)]
    for ev in events:
        await queue.publish(ev)
    # Simulate crash/redelivery of duplicates evt-0 and evt-1
    await queue.publish(events[0])
    await queue.publish(events[1])

    written = await worker.drain_all()
    assert written == 5
    assert len(warehouse.events_by_id) == 5
    assert await queue.pending_count() == 0


@pytest.mark.asyncio
async def test_resilient_publisher_spillover_and_lossless_replay() -> None:
    queue = InMemoryEventLedgerQueue(fail_on_publish=True)
    metrics = FinOpsMetrics()
    publisher = ResilientLedgerPublisher(primary=queue, metrics=metrics)

    ev = _make_event(99)
    await publisher.publish(ev)

    assert len(publisher.spillover_buffer) == 1
    replayed = replay_spillover_lines(publisher.spillover_buffer)
    assert len(replayed) == 1
    assert replayed[0].event_id == "evt-99"
    assert replayed[0].payload["cost_micro_usd"] == 450


@pytest.mark.asyncio
async def test_redis_stream_and_gcp_pubsub_ledger_adapters() -> None:
    ev = _make_event(7)
    roundtrip = deserialize_ledger_event(serialize_ledger_event(ev))
    assert roundtrip == ev

    fake_redis = _FakeRedisStream()
    redis_adapter = RedisStreamLedgerPublisher(fake_redis)
    await redis_adapter.publish(ev)
    assert await redis_adapter.pending_count() == 1
    batch = await redis_adapter.pop_batch(10)
    assert len(batch) == 1
    assert batch[0].event_id == "evt-7"

    fake_pubsub = _FakePubSubClient()
    pubsub_adapter = PubSubLedgerPublisher(
        project_id="aegis-finops-prod",
        topic_id="finops-ledger-events",
        client=fake_pubsub,
    )
    await pubsub_adapter.publish(ev)
    assert len(fake_pubsub.published) == 1
    topic, raw_bytes, attrs = fake_pubsub.published[0]
    assert topic == "projects/aegis-finops-prod/topics/finops-ledger-events"
    assert attrs["event_id"] == "evt-7"
    assert deserialize_ledger_event(raw_bytes.decode("utf-8")).request_id == "req-7"

    with pytest.raises(ValueError):
        PubSubLedgerPublisher(project_id="   ")


@pytest.mark.asyncio
async def test_ledger_worker_flush_once_and_run_forever_stop() -> None:
    import asyncio

    queue = InMemoryEventLedgerQueue()
    warehouse = _IdempotentMemoryWarehouse()
    metrics = FinOpsMetrics()
    worker = LedgerWorker(
        source=queue,
        warehouse=warehouse,
        metrics=metrics,
        batch_size=2,
        flush_interval_s=0.01,
    )
    await queue.publish(_make_event(10))
    assert await worker.flush_once() == 1
    assert len(warehouse.events_by_id) == 1

    await queue.publish(_make_event(11))
    task = asyncio.create_task(worker.run_forever())
    await asyncio.sleep(0.03)
    worker.stop()
    await task
    assert "evt-11" in warehouse.events_by_id

    assert replay_spillover_lines(["", '{"spillover": false}']) == []
    with pytest.raises(ValueError):
        LedgerWorker(source=queue, warehouse=warehouse, batch_size=0)
