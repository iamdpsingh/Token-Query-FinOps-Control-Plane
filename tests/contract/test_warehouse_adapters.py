"""Contract tests for DuckDBWarehouseClient and BigQueryWarehouseClient adapters."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from finops.adapters.gcp.bigquery_warehouse import BigQueryWarehouseClient
from finops.adapters.local.duckdb_warehouse import DuckDBWarehouseClient
from finops.domain.models import LedgerEvent, LedgerEventType
from finops.domain.pricing import BIGQUERY_MIN_BILLABLE_BYTES


class _FakeField:
    def __init__(self, name: str) -> None:
        self.name = name


class _FakeRowIterator:
    def __init__(self, cols: list[str], rows: list[tuple[Any, ...]]) -> None:
        self.schema = [_FakeField(c) for c in cols]
        self._rows = rows

    def __iter__(self) -> Any:
        return iter(self._rows)


class _FakeBQJob:
    def __init__(
        self,
        *,
        processed: int,
        billed: int,
        cols: list[str] | None = None,
        rows: list[tuple[Any, ...]] | None = None,
    ) -> None:
        self.total_bytes_processed = processed
        self.total_bytes_billed = billed
        self._cols = cols or ["cnt"]
        self._rows = rows or [(42,)]

    def result(self, *, max_results: int | None = None) -> _FakeRowIterator:
        return _FakeRowIterator(self._cols, self._rows)


class _FakeBQClient:
    def __init__(self, processed: int = 512 * 1024) -> None:
        self.processed = processed
        self.inserted: list[tuple[str, list[dict[str, Any]], list[str] | None]] = []

    def query(self, query: str, *, job_config: Any = None) -> _FakeBQJob:
        return _FakeBQJob(processed=self.processed, billed=self.processed)

    def insert_rows_json(
        self,
        table: str,
        json_rows: list[dict[str, Any]],
        *,
        row_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        self.inserted.append((table, json_rows, row_ids))
        return []


@pytest.mark.asyncio
async def test_duckdb_warehouse_estimate_execute_and_idempotent_ledger() -> None:
    wh = DuckDBWarehouseClient(db_path=":memory:")
    try:
        # Unpartitioned events query scans huge bytes vs pruned query
        unpruned = await wh.estimate_query(sql="SELECT event_id FROM events", dialect="bigquery")
        pruned = await wh.estimate_query(
            sql=(
                "SELECT event_id FROM events "
                "WHERE event_ts >= '2026-12-01 00:00:00' AND event_ts < '2026-12-02 00:00:00'"
            ),
            dialect="bigquery",
        )
        assert unpruned.estimated_bytes > pruned.estimated_bytes * 10

        exec_res = await wh.execute_readonly(
            sql="SELECT tenant_id, display_name FROM dim_tenants ORDER BY tenant_id",
            dialect="duckdb",
            max_rows=10,
        )
        assert exec_res.columns == ("tenant_id", "display_name")
        assert exec_res.row_count == 2

        ev1 = LedgerEvent(
            event_id="ev-llm-1",
            event_type=LedgerEventType.LLM_REQUEST,
            event_ts=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
            request_id="req-1",
            tenant_id="tenant_acme",
            feature_tag="support",
            payload={
                "provider": "mock",
                "routed_model": "gemini-2.5-flash",
                "route_tier": "fast",
                "cache_status": "MISS",
                "input_tokens": 100,
                "output_tokens": 40,
                "cost_micro_usd": 300,
                "baseline_micro_usd": 1500,
            },
        )
        ev2 = LedgerEvent(
            event_id="ev-sql-1",
            event_type=LedgerEventType.SQL_QUERY,
            event_ts=datetime(2026, 12, 1, 12, 1, tzinfo=UTC),
            request_id="req-2",
            tenant_id="tenant_acme",
            feature_tag="support",
            payload={
                "dialect": "bigquery",
                "verdict": "BLOCKED",
                "primary_rule": "MISSING_PARTITION_FILTER",
                "estimated_bytes": 500_000_000_000,
                "billable_bytes": 500_000_000_000,
                "estimated_micro_usd": 2_842_171,
                "actual_micro_usd": 0,
            },
        )
        assert await wh.write_ledger_batch([ev1, ev2]) == 2
        # Duplicate redelivery writes 0 new rows
        assert await wh.write_ledger_batch([ev1, ev2]) == 0

        econ = await wh.query_unit_economics(tenant_id="tenant_acme")
        assert len(econ) == 1
        assert econ[0]["llm_cost_micro_usd"] == 300
        assert econ[0]["llm_saved_micro_usd"] == 1200
        assert econ[0]["sql_saved_micro_usd"] == 2_842_171
    finally:
        wh.close()


@pytest.mark.asyncio
async def test_bigquery_warehouse_min_billing_and_idempotent_row_ids() -> None:
    fake_bq = _FakeBQClient(processed=256 * 1024)  # 256 KiB < 10 MiB minimum
    wh = BigQueryWarehouseClient(
        project_id="aegis-finops-prod",
        dataset_id="finops_ledger",
        client=fake_bq,
    )
    est = await wh.estimate_query(sql="SELECT tenant_id FROM dim_tenants", dialect="bigquery")
    assert est.estimated_bytes == 256 * 1024
    assert est.billable_bytes == BIGQUERY_MIN_BILLABLE_BYTES
    assert est.estimated_micro_usd > 0

    exec_res = await wh.execute_readonly(
        sql="SELECT COUNT(*) AS cnt FROM dim_tenants",
        dialect="bigquery",
    )
    assert exec_res.columns == ("cnt",)
    assert exec_res.rows == ((42,),)

    ev = LedgerEvent(
        event_id="bq-ev-1",
        event_type=LedgerEventType.LLM_REQUEST,
        event_ts=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        request_id="req-bq-1",
        tenant_id="tenant_acme",
        feature_tag="search",
        payload={"cost_micro_usd": 100},
    )
    assert await wh.write_ledger_batch([ev]) == 1
    assert fake_bq.inserted[0][0] == "aegis-finops-prod.finops_ledger.raw_llm_events"
    assert fake_bq.inserted[0][2] == ["bq-ev-1"]

    with pytest.raises(ValueError):
        BigQueryWarehouseClient(project_id="  ")
