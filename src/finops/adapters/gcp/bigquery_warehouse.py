"""GCP BigQuery WarehouseClient adapter (dry-run scan estimation + idempotent ledger writes)."""

from __future__ import annotations

import asyncio
import importlib
from typing import Any, Protocol

from finops.domain.errors import ControlPlaneUnavailableError, UpstreamProviderError
from finops.domain.models import (
    LedgerEvent,
    LedgerEventType,
    SqlEstimate,
    SqlExecutionResult,
)
from finops.domain.pricing import calculate_bigquery_scan_micro_usd
from finops.domain.sql_guard import analyze_sql_ast


class _BigQueryRowIterator(Protocol):
    @property
    def schema(self) -> list[Any]: ...

    def __iter__(self) -> Any: ...


class _BigQueryJob(Protocol):
    @property
    def total_bytes_processed(self) -> int | None: ...

    @property
    def total_bytes_billed(self) -> int | None: ...

    def result(self, *, max_results: int | None = None) -> _BigQueryRowIterator: ...


class _BigQueryClient(Protocol):
    def query(self, query: str, *, job_config: Any = None) -> _BigQueryJob: ...

    def insert_rows_json(
        self,
        table: str,
        json_rows: list[dict[str, Any]],
        *,
        row_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]: ...


class BigQueryWarehouseClient:
    """Production BigQuery adapter with exact 10 MiB minimum billing dry-run estimation."""

    dialect: str = "bigquery"

    def __init__(
        self,
        *,
        project_id: str,
        dataset_id: str = "finops_ledger",
        client: _BigQueryClient | None = None,
    ) -> None:
        if not project_id.strip():
            raise ValueError("project_id is required for BigQueryWarehouseClient")
        self._project_id = project_id
        self._dataset_id = dataset_id
        self._client = client

    def _get_client_and_module(self) -> tuple[_BigQueryClient, Any | None]:
        if self._client is not None:
            return self._client, None
        try:
            bq = importlib.import_module("google.cloud.bigquery")
        except ImportError as exc:
            raise ControlPlaneUnavailableError(
                "google-cloud-bigquery is required for BigQueryWarehouseClient"
            ) from exc
        client: _BigQueryClient = bq.Client(project=self._project_id)
        self._client = client
        return client, bq

    async def estimate_query(self, *, sql: str, dialect: str) -> SqlEstimate:
        analysis = analyze_sql_ast(sql, dialect=dialect)
        client, bq_mod = self._get_client_and_module()
        job_config: Any = (
            bq_mod.QueryJobConfig(dry_run=True, use_query_cache=False)
            if bq_mod is not None
            else {"dry_run": True, "use_query_cache": False}
        )

        def _dry_run() -> _BigQueryJob:
            return client.query(sql, job_config=job_config)

        try:
            job = await asyncio.to_thread(_dry_run)
        except Exception as exc:
            raise UpstreamProviderError(
                f"BigQuery dry-run estimation failed: {exc}",
                details={"dialect": dialect},
            ) from exc

        estimated_bytes = int(job.total_bytes_processed or 0)
        table_count = max(1, len(analysis.referenced_tables))
        billable_bytes, micro_usd = calculate_bigquery_scan_micro_usd(
            estimated_bytes=estimated_bytes,
            table_count=table_count,
        )
        return SqlEstimate(
            estimated_bytes=estimated_bytes,
            billable_bytes=billable_bytes,
            estimated_micro_usd=micro_usd,
            referenced_tables=analysis.referenced_tables,
        )

    async def execute_readonly(
        self,
        *,
        sql: str,
        dialect: str,
        max_rows: int = 1000,
    ) -> SqlExecutionResult:
        analysis = analyze_sql_ast(sql, dialect=dialect)
        client, bq_mod = self._get_client_and_module()
        job_config: Any = (
            bq_mod.QueryJobConfig(dry_run=False, use_query_cache=True)
            if bq_mod is not None
            else {"dry_run": False, "use_query_cache": True}
        )

        def _run() -> tuple[tuple[str, ...], tuple[tuple[Any, ...], ...], int]:
            job = client.query(sql, job_config=job_config)
            iterator = job.result(max_results=max_rows)
            cols = tuple(str(field.name) for field in iterator.schema)
            rows = tuple(
                tuple(row.values()) if isinstance(row, dict) else tuple(row) for row in iterator
            )
            billed = int(job.total_bytes_billed or job.total_bytes_processed or 0)
            return cols, rows, billed

        try:
            cols, rows, billed_bytes = await asyncio.to_thread(_run)
        except Exception as exc:
            raise UpstreamProviderError(
                f"BigQuery execution failed: {exc}",
                details={"dialect": dialect},
            ) from exc

        billable_bytes, actual_micro_usd = calculate_bigquery_scan_micro_usd(
            estimated_bytes=billed_bytes,
            table_count=max(1, len(analysis.referenced_tables)),
        )
        return SqlExecutionResult(
            columns=cols,
            rows=rows,
            row_count=len(rows),
            actual_bytes=billable_bytes,
            actual_micro_usd=actual_micro_usd,
        )

    async def write_ledger_batch(self, events: list[LedgerEvent]) -> int:
        if not events:
            return 0
        client, _ = self._get_client_and_module()
        llm_rows: list[dict[str, Any]] = []
        llm_ids: list[str] = []
        sql_rows: list[dict[str, Any]] = []
        sql_ids: list[str] = []

        for ev in events:
            base: dict[str, Any] = {
                "event_id": ev.event_id,
                "request_id": ev.request_id,
                "tenant_id": ev.tenant_id,
                "feature_tag": ev.feature_tag,
                "event_ts": ev.event_ts.isoformat(),
                **ev.payload,
            }
            if ev.event_type is LedgerEventType.LLM_REQUEST:
                llm_rows.append(base)
                llm_ids.append(ev.event_id)
            elif ev.event_type is LedgerEventType.SQL_QUERY:
                sql_rows.append(base)
                sql_ids.append(ev.event_id)

        def _insert() -> int:
            written = 0
            if llm_rows:
                table = f"{self._project_id}.{self._dataset_id}.raw_llm_events"
                errors = client.insert_rows_json(table, llm_rows, row_ids=llm_ids)
                if errors:
                    raise UpstreamProviderError(
                        "BigQuery raw_llm_events insert returned errors",
                        details={"errors": errors},
                    )
                written += len(llm_rows)
            if sql_rows:
                table = f"{self._project_id}.{self._dataset_id}.raw_sql_events"
                errors = client.insert_rows_json(table, sql_rows, row_ids=sql_ids)
                if errors:
                    raise UpstreamProviderError(
                        "BigQuery raw_sql_events insert returned errors",
                        details={"errors": errors},
                    )
                written += len(sql_rows)
            return written

        return await asyncio.to_thread(_insert)
