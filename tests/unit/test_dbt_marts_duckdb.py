"""Tests executing the dbt Core FinOps SQL marts against real DuckDB + Grafana validation."""

from __future__ import annotations

import json
import re
from pathlib import Path

import duckdb

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DBT_DIR = _REPO_ROOT / "warehouse" / "dbt"
_GRAFANA_DASHBOARD = (
    _REPO_ROOT / "infra" / "docker" / "grafana" / "dashboards" / "finops_overview.json"
)

_SOURCE_RE = re.compile(r"\{\{\s*source\(['\"][^'\"]+['\"],\s*['\"]([^'\"]+)['\"]\)\s*\}\}")
_REF_RE = re.compile(r"\{\{\s*ref\(['\"]([^'\"]+)['\"]\)\s*\}\}")


def _compile_dbt_sql(sql_path: Path) -> str:
    text = sql_path.read_text(encoding="utf-8")
    text = _SOURCE_RE.sub(r"\1", text)
    return _REF_RE.sub(r"\1", text)


def test_dbt_staging_marts_and_reconciliation_in_duckdb() -> None:
    conn = duckdb.connect(":memory:")
    conn.execute(
        """
        CREATE TABLE raw_llm_events (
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
    conn.execute(
        """
        CREATE TABLE raw_sql_events (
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

    conn.execute(
        """
        INSERT INTO raw_llm_events VALUES
            ('e1', 'r1', 'tenant_a', 'support', '2026-12-01 10:00:00', 'mock', 'auto',
             'gemini-2.5-flash', 'fast', 'MISS', 400, 120, 100, 0, 420, 4200, 4.2, 42.0),
            ('e2', 'r2', 'tenant_a', 'support', '2026-12-01 10:01:00', 'mock', 'auto',
             'gemini-2.5-flash', 'cached', 'HIT_SEMANTIC', 0, 0, 0, 0, 0, 4200, 3.1, 0.0)
        """
    )
    conn.execute(
        """
        INSERT INTO raw_sql_events VALUES
            ('s1', 'r3', 'tenant_a', 'support', '2026-12-01 10:02:00', 'bigquery',
             'BLOCKED', 'MISSING_PARTITION_FILTER', 536870912000, 536870912000, 3125000, 0),
            ('s2', 'r4', 'tenant_a', 'support', '2026-12-01 10:03:00', 'bigquery',
             'ALLOWED', 'NONE', 10485760, 10485760, 61, 61)
        """
    )

    # Materialize staging views and mart tables exactly as defined in warehouse/dbt
    for view_name in ("stg_llm_events", "stg_sql_events"):
        sql = _compile_dbt_sql(_DBT_DIR / "models" / "staging" / f"{view_name}.sql")
        conn.execute(f"CREATE VIEW {view_name} AS {sql}")

    for table_name in ("fct_llm_spend", "fct_warehouse_scans", "mart_tenant_unit_economics"):
        sql = _compile_dbt_sql(_DBT_DIR / "models" / "marts" / f"{table_name}.sql")
        conn.execute(f"CREATE TABLE {table_name} AS {sql}")

    row = conn.execute(
        """
        SELECT llm_requests, llm_cache_hits, llm_cost_micro_usd, llm_saved_micro_usd,
               sql_queries, sql_blocked_queries, sql_cost_micro_usd, sql_saved_micro_usd,
               total_cost_micro_usd, total_saved_micro_usd
        FROM mart_tenant_unit_economics
        WHERE tenant_id = 'tenant_a' AND feature_tag = 'support'
        """
    ).fetchone()
    assert row is not None
    assert row == (2, 1, 420, 7980, 2, 1, 61, 3125000, 481, 3132980)

    # Execute the singular dbt reconciliation test: must return 0 failing rows
    recon_sql = _compile_dbt_sql(_DBT_DIR / "tests" / "assert_llm_spend_reconciles.sql")
    failures = conn.execute(recon_sql).fetchall()
    assert failures == []
    conn.close()


def test_grafana_dashboard_and_dbt_configs_valid() -> None:
    assert (_DBT_DIR / "dbt_project.yml").exists()
    assert (_DBT_DIR / "profiles.yml").exists()

    dashboard = json.loads(_GRAFANA_DASHBOARD.read_text(encoding="utf-8"))
    assert dashboard["uid"] == "aegis-finops-overview"
    assert dashboard["style"] == "dark"
    assert len(dashboard["panels"]) >= 8
    exprs = " ".join(
        t["expr"] for p in dashboard["panels"] for t in p.get("targets", []) if "expr" in t
    )
    assert "finops_llm_cost_usd_total" in exprs
    assert "finops_gateway_overhead_seconds_bucket" in exprs
    assert "finops_sql_queries_total" in exprs
