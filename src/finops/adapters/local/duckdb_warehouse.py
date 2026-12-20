"""Local DuckDB WarehouseClient for ledger storage, dry-run estimation, and read-only SQL."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import duckdb
import sqlglot

from finops.domain.errors import InvalidRequestError
from finops.domain.models import (
    LedgerEvent,
    LedgerEventType,
    SqlEstimate,
    SqlExecutionResult,
)
from finops.domain.pricing import calculate_bigquery_scan_micro_usd
from finops.domain.sql_guard import SqlTableCatalog, analyze_sql_ast, default_sql_catalog


class DuckDBWarehouseClient:
    """Thread-safe local DuckDB warehouse backing ledger writes, SQL dry runs, and analytics."""

    dialect: str = "duckdb"

    def __init__(
        self,
        *,
        db_path: str = ":memory:",
        catalog: SqlTableCatalog | None = None,
    ) -> None:
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._db_path = db_path
        self._catalog = catalog if catalog is not None else default_sql_catalog()
        self._conn = duckdb.connect(db_path)
        self._lock = asyncio.Lock()
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS raw_llm_events (
                event_id VARCHAR PRIMARY KEY,
                request_id VARCHAR,
                tenant_id VARCHAR,
                feature_tag VARCHAR,
                event_ts TIMESTAMP,
                provider VARCHAR,
                requested_model VARCHAR,
                routed_model VARCHAR,
                route_tier VARCHAR,
                cache_status VARCHAR,
                input_tokens BIGINT,
                output_tokens BIGINT,
                cached_input_tokens BIGINT,
                reasoning_tokens BIGINT,
                cost_micro_usd BIGINT,
                baseline_micro_usd BIGINT,
                gateway_overhead_ms DOUBLE,
                upstream_latency_ms DOUBLE
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS raw_sql_events (
                event_id VARCHAR PRIMARY KEY,
                request_id VARCHAR,
                tenant_id VARCHAR,
                feature_tag VARCHAR,
                event_ts TIMESTAMP,
                dialect VARCHAR,
                verdict VARCHAR,
                primary_rule VARCHAR,
                estimated_bytes BIGINT,
                billable_bytes BIGINT,
                estimated_micro_usd BIGINT,
                actual_micro_usd BIGINT
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS dim_tenants (
                tenant_id VARCHAR PRIMARY KEY,
                display_name VARCHAR,
                plan_tier VARCHAR
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS orders (
                order_id VARCHAR PRIMARY KEY,
                tenant_id VARCHAR,
                status VARCHAR,
                total_micro_usd BIGINT,
                order_date DATE
            )
            """
        )
        self._conn.execute(
            """
            INSERT OR IGNORE INTO dim_tenants VALUES
                ('tenant_acme', 'Acme Corp', 'enterprise'),
                ('tenant_beta', 'Beta Labs', 'growth')
            """
        )
        self._conn.execute(
            """
            INSERT OR IGNORE INTO orders VALUES
                ('ORD-1001', 'tenant_acme', 'completed', 125000000, DATE '2026-12-01'),
                ('ORD-1002', 'tenant_acme', 'completed', 89500000, DATE '2026-12-02'),
                ('ORD-2001', 'tenant_beta', 'pending', 42000000, DATE '2026-12-01')
            """
        )

    async def estimate_query(self, *, sql: str, dialect: str) -> SqlEstimate:
        """Estimate bytes scanned and BigQuery-equivalent scan cost using catalog statistics."""
        analysis = analyze_sql_ast(sql, dialect=dialect, catalog=self._catalog)
        referenced = analysis.referenced_tables
        pruned = set(analysis.pruned_tables)
        has_star = any(v.rule_id == "SELECT_STAR_WIDE_TABLE" for v in analysis.violations)
        has_cross = any(v.rule_id == "CARTESIAN_CROSS_JOIN" for v in analysis.violations)

        total_bytes = 0
        for table_name in referenced:
            entry = self._catalog.lookup(table_name)
            if entry is None:
                total_bytes += 2 * 1024 * 1024
                continue
            table_bytes = entry.full_scan_bytes
            if table_name in pruned:
                table_bytes = int(table_bytes * entry.pruned_scan_ratio)
            if not has_star and entry.column_count > 10:
                # Columnar projection scans only the projected fraction of columns
                col_ratio = min(1.0, max(0.15, len(entry.key_columns) / entry.column_count))
                table_bytes = int(table_bytes * col_ratio)
            total_bytes += max(1024, table_bytes)

        if has_cross:
            total_bytes = max(total_bytes * 4, 250 * 1024**3)

        table_count = max(1, len(referenced))
        billable_bytes, micro_usd = calculate_bigquery_scan_micro_usd(
            estimated_bytes=total_bytes,
            table_count=table_count,
        )
        return SqlEstimate(
            estimated_bytes=total_bytes,
            billable_bytes=billable_bytes,
            estimated_micro_usd=micro_usd,
            referenced_tables=referenced,
        )

    async def execute_readonly(
        self,
        *,
        sql: str,
        dialect: str,
        max_rows: int = 1000,
    ) -> SqlExecutionResult:
        estimate = await self.estimate_query(sql=sql, dialect=dialect)
        clamped_limit = max(1, min(max_rows, 5000))
        parsed = sqlglot.parse_one(sql, read=dialect if dialect != "ansi" else None)
        limited_sql = parsed.sql(dialect="duckdb")

        async with self._lock:
            try:
                cursor = self._conn.execute(limited_sql)
                columns = tuple(desc[0] for desc in (cursor.description or []))
                raw_rows = cursor.fetchmany(clamped_limit)
            except duckdb.Error as exc:
                raise InvalidRequestError(
                    f"DuckDB read-only execution error: {exc}",
                    details={"dialect": dialect},
                ) from exc

        rows = tuple(tuple(r) for r in raw_rows)
        return SqlExecutionResult(
            columns=columns,
            rows=rows,
            row_count=len(rows),
            actual_bytes=estimate.billable_bytes,
            actual_micro_usd=estimate.estimated_micro_usd,
        )

    async def write_ledger_batch(self, events: list[LedgerEvent]) -> int:
        if not events:
            return 0
        written = 0
        async with self._lock:
            for ev in events:
                p = ev.payload
                if ev.event_type is LedgerEventType.LLM_REQUEST:
                    before = self._count_id("raw_llm_events", ev.event_id)
                    self._conn.execute(
                        """
                        INSERT OR IGNORE INTO raw_llm_events VALUES (
                            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                        )
                        """,
                        [
                            ev.event_id,
                            ev.request_id,
                            ev.tenant_id,
                            ev.feature_tag,
                            ev.event_ts.replace(tzinfo=None),
                            str(p.get("provider", "mock")),
                            str(p.get("requested_model", "auto")),
                            str(p.get("routed_model", "gemini-2.5-flash")),
                            str(p.get("route_tier", "fast")),
                            str(p.get("cache_status", "MISS")),
                            int(p.get("input_tokens", 0)),
                            int(p.get("output_tokens", 0)),
                            int(p.get("cached_input_tokens", 0)),
                            int(p.get("reasoning_tokens", 0)),
                            int(p.get("cost_micro_usd", 0)),
                            int(p.get("baseline_micro_usd", 0)),
                            float(p.get("gateway_overhead_ms", 0.0)),
                            float(p.get("upstream_latency_ms", 0.0)),
                        ],
                    )
                    if before == 0:
                        written += 1
                elif ev.event_type is LedgerEventType.SQL_QUERY:
                    before = self._count_id("raw_sql_events", ev.event_id)
                    self._conn.execute(
                        """
                        INSERT OR IGNORE INTO raw_sql_events VALUES (
                            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                        )
                        """,
                        [
                            ev.event_id,
                            ev.request_id,
                            ev.tenant_id,
                            ev.feature_tag,
                            ev.event_ts.replace(tzinfo=None),
                            str(p.get("dialect", "bigquery")),
                            str(p.get("verdict", "ALLOWED")),
                            str(p.get("primary_rule", "NONE")),
                            int(p.get("estimated_bytes", 0)),
                            int(p.get("billable_bytes", 0)),
                            int(p.get("estimated_micro_usd", 0)),
                            int(p.get("actual_micro_usd", 0)),
                        ],
                    )
                    if before == 0:
                        written += 1
        return written

    def _count_id(self, table: str, event_id: str) -> int:
        if table == "raw_llm_events":
            row = self._conn.execute(
                "SELECT COUNT(*) FROM raw_llm_events WHERE event_id = ?",
                [event_id],
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM raw_sql_events WHERE event_id = ?",
                [event_id],
            ).fetchone()
        return int(row[0]) if row is not None else 0

    async def query_unit_economics(
        self,
        *,
        tenant_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Aggregate LLM + SQL spend and savings by tenant_id and feature_tag."""
        async with self._lock:
            rows = self._conn.execute(
                """
                WITH llm AS (
                    SELECT
                        tenant_id,
                        feature_tag,
                        COUNT(*) AS llm_requests,
                        SUM(CASE WHEN cache_status IN ('HIT_L1', 'HIT_SEMANTIC')
                                 THEN 1 ELSE 0 END) AS llm_cache_hits,
                        COALESCE(SUM(cost_micro_usd), 0) AS llm_cost_micro_usd,
                        COALESCE(SUM(GREATEST(baseline_micro_usd - cost_micro_usd, 0)), 0)
                            AS llm_saved_micro_usd
                    FROM raw_llm_events
                    GROUP BY 1, 2
                ),
                sqlq AS (
                    SELECT
                        tenant_id,
                        feature_tag,
                        COUNT(*) AS sql_queries,
                        SUM(CASE WHEN verdict = 'BLOCKED' THEN 1 ELSE 0 END) AS sql_blocked,
                        COALESCE(SUM(actual_micro_usd), 0) AS sql_cost_micro_usd,
                        COALESCE(SUM(CASE WHEN verdict = 'BLOCKED'
                                          THEN estimated_micro_usd ELSE 0 END), 0)
                            AS sql_saved_micro_usd
                    FROM raw_sql_events
                    GROUP BY 1, 2
                ),
                keys AS (
                    SELECT tenant_id, feature_tag FROM llm
                    UNION
                    SELECT tenant_id, feature_tag FROM sqlq
                )
                SELECT
                    k.tenant_id,
                    k.feature_tag,
                    COALESCE(l.llm_requests, 0),
                    COALESCE(l.llm_cache_hits, 0),
                    COALESCE(l.llm_cost_micro_usd, 0),
                    COALESCE(l.llm_saved_micro_usd, 0),
                    COALESCE(s.sql_queries, 0),
                    COALESCE(s.sql_blocked, 0),
                    COALESCE(s.sql_cost_micro_usd, 0),
                    COALESCE(s.sql_saved_micro_usd, 0)
                FROM keys k
                LEFT JOIN llm l ON k.tenant_id = l.tenant_id AND k.feature_tag = l.feature_tag
                LEFT JOIN sqlq s ON k.tenant_id = s.tenant_id AND k.feature_tag = s.feature_tag
                ORDER BY k.tenant_id, k.feature_tag
                """
            ).fetchall()

        results: list[dict[str, Any]] = []
        for r in rows:
            tid = str(r[0])
            if tenant_id is not None and tid != tenant_id:
                continue
            llm_reqs = int(r[2])
            llm_hits = int(r[3])
            llm_cost = int(r[4])
            llm_saved = int(r[5])
            sql_q = int(r[6])
            sql_blk = int(r[7])
            sql_cost = int(r[8])
            sql_saved = int(r[9])
            results.append(
                {
                    "tenant_id": tid,
                    "feature_tag": str(r[1]),
                    "llm_requests": llm_reqs,
                    "llm_cache_hits": llm_hits,
                    "llm_cache_hit_rate": round(llm_hits / llm_reqs, 4) if llm_reqs > 0 else 0.0,
                    "llm_cost_micro_usd": llm_cost,
                    "llm_saved_micro_usd": llm_saved,
                    "sql_queries": sql_q,
                    "sql_blocked_queries": sql_blk,
                    "sql_cost_micro_usd": sql_cost,
                    "sql_saved_micro_usd": sql_saved,
                    "total_cost_micro_usd": llm_cost + sql_cost,
                    "total_saved_micro_usd": llm_saved + sql_saved,
                }
            )
        return results

    def close(self) -> None:
        self._conn.close()
