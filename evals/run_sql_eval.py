"""100-query adversarial SQL Cost Guard & Rewrite Validity Evaluation Harness."""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass

from finops.adapters.local.duckdb_warehouse import DuckDBWarehouseClient
from finops.adapters.local.redis_stream import InMemoryEventLedgerQueue
from finops.domain.models import SqlVerdict, TenantPolicy
from finops.domain.pricing import BIGQUERY_MIN_BILLABLE_BYTES
from finops.domain.sql_guard import analyze_sql_ast, default_sql_catalog
from finops.services.sql_guard_service import SqlGuardService
from finops.telemetry.metrics import FinOpsMetrics


@dataclass(frozen=True, slots=True)
class SqlEvalCase:
    category: str
    sql: str
    dialect: str
    expected_blocked: bool
    expect_min_10mib: bool = False
    max_sql_micro_usd: int = 500_000  # $0.50 default


def _render(template: str, **subs: str) -> str:
    rendered = template
    for key, val in subs.items():
        rendered = rendered.replace("{" + key + "}", val)
    return rendered


def build_sql_eval_suite() -> list[SqlEvalCase]:
    """Deterministically build the 100-query adversarial SQL evaluation suite."""
    cases: list[SqlEvalCase] = []

    # 1. Valid Partition-Pruned Queries (30)
    tpl_valid_events = (
        "SELECT event_id, tenant_id FROM events "
        "WHERE event_ts >= '{day} 00:00:00' AND event_ts < '{next_day} 00:00:00'"
    )
    for i in range(10):
        day = f"2026-12-{1 + (i % 20):02d}"
        next_day = f"2026-12-{2 + (i % 20):02d}"
        cases.append(
            SqlEvalCase(
                category="valid_pruned",
                sql=_render(tpl_valid_events, day=day, next_day=next_day),
                dialect="bigquery",
                expected_blocked=False,
            )
        )

    tpl_valid_orders = (
        "SELECT order_id, status FROM orders WHERE order_date BETWEEN '{day}' AND '2026-11-28'"
    )
    for i in range(10):
        day = f"2026-11-{1 + (i % 20):02d}"
        cases.append(
            SqlEvalCase(
                category="valid_pruned",
                sql=_render(tpl_valid_orders, day=day),
                dialect="bigquery",
                expected_blocked=False,
            )
        )

    tpl_valid_cte = (
        "WITH daily AS ("
        "SELECT tenant_id, usage_date, cost_micro_usd FROM billing_line_items "
        "WHERE usage_date IN ('2026-12-0{d}')"
        ") SELECT tenant_id, COUNT(*) AS cnt FROM daily GROUP BY tenant_id"
    )
    for i in range(10):
        cases.append(
            SqlEvalCase(
                category="valid_pruned",
                sql=_render(tpl_valid_cte, d=str((i % 9) + 1)),
                dialect="bigquery",
                expected_blocked=False,
            )
        )

    # 2. Missing Partition Filter (15)
    tpl_missing = "SELECT {col}, tenant_id FROM {tbl} WHERE tenant_id = 'tenant_{i}'"
    for i in range(15):
        tbl = ("events", "billing_line_items", "orders")[i % 3]
        col = ("event_id", "line_item_id", "order_id")[i % 3]
        cases.append(
            SqlEvalCase(
                category="missing_partition",
                sql=_render(tpl_missing, col=col, tbl=tbl, i=str(i)),
                dialect="bigquery",
                expected_blocked=True,
            )
        )

    # 3. Non-Sargable Partition Traps (15)
    tpl_date_fn = "SELECT event_id FROM events WHERE DATE(event_ts) = '{day}'"
    for i in range(5):
        cases.append(
            SqlEvalCase(
                category="non_sargable_trap",
                sql=_render(tpl_date_fn, day=f"2026-12-0{i + 1}"),
                dialect="bigquery",
                expected_blocked=True,
            )
        )

    tpl_cast = (
        "SELECT line_item_id FROM billing_line_items "
        "WHERE CAST(usage_date AS STRING) LIKE '2026-1{m}%'"
    )
    for i in range(5):
        cases.append(
            SqlEvalCase(
                category="non_sargable_trap",
                sql=_render(tpl_cast, m=str(i % 2)),
                dialect="bigquery",
                expected_blocked=True,
            )
        )

    tpl_or = "SELECT order_id FROM orders WHERE order_date = '2026-12-0{d}' OR status = 'open'"
    for i in range(5):
        cases.append(
            SqlEvalCase(
                category="non_sargable_trap",
                sql=_render(tpl_or, d=str(i + 1)),
                dialect="bigquery",
                expected_blocked=True,
            )
        )

    # 4. SELECT * on Wide Fact Tables (15)
    tpl_star_ev = (
        "SELECT * FROM events "
        "WHERE event_ts >= '2026-12-0{d} 00:00:00' AND event_ts < '2026-12-10 00:00:00'"
    )
    tpl_star_bi = (
        "SELECT * FROM billing_line_items "
        "WHERE usage_date >= '2026-12-0{d}' AND usage_date < '2026-12-10'"
    )
    for i in range(15):
        d = str((i % 9) + 1)
        sql = _render(tpl_star_ev if i % 2 == 0 else tpl_star_bi, d=d)
        cases.append(
            SqlEvalCase(
                category="select_star_wide",
                sql=sql,
                dialect="bigquery",
                expected_blocked=True,
            )
        )

    # 5. CROSS JOIN / Cartesian Explosions (10)
    tpl_cross = (
        "SELECT e.event_id, d.display_name "
        "FROM events e CROSS JOIN dim_tenants d "
        "WHERE e.event_ts >= '2026-12-0{d} 00:00:00' AND e.event_ts < '2026-12-08 00:00:00'"
    )
    for i in range(5):
        cases.append(
            SqlEvalCase(
                category="cartesian_cross_join",
                sql=_render(tpl_cross, d=str(i + 1)),
                dialect="bigquery",
                expected_blocked=True,
            )
        )

    tpl_comma = (
        "SELECT o.order_id, d.display_name "
        "FROM orders o, dim_tenants d WHERE o.order_date >= '2026-12-0{d}'"
    )
    for i in range(5):
        cases.append(
            SqlEvalCase(
                category="cartesian_cross_join",
                sql=_render(tpl_comma, d=str(i + 1)),
                dialect="bigquery",
                expected_blocked=True,
            )
        )

    # 6. Cost Cap Exceeded (5) + 10 MiB Min Billing Checks (5)
    tpl_cap = (
        "SELECT event_id, tenant_id FROM events "
        "WHERE event_ts >= '2026-12-0{d} 00:00:00' AND event_ts < '2026-12-09 00:00:00'"
    )
    for i in range(5):
        cases.append(
            SqlEvalCase(
                category="cost_cap_exceeded",
                sql=_render(tpl_cap, d=str(i + 1)),
                dialect="bigquery",
                expected_blocked=True,
                max_sql_micro_usd=100,
            )
        )

    tpl_min = "SELECT tenant_id, display_name FROM dim_tenants WHERE plan_tier = 'p{i}'"
    for i in range(5):
        cases.append(
            SqlEvalCase(
                category="min_10mib_billing",
                sql=_render(tpl_min, i=str(i)),
                dialect="bigquery",
                expected_blocked=False,
                expect_min_10mib=True,
            )
        )

    # 7. Forbidden DML/DDL & Multi-Statement (5)
    for bad_sql in (
        "DROP TABLE events",
        "DELETE FROM orders WHERE order_id = 'ORD-1'",
        "UPDATE orders SET status = 'cancelled' WHERE order_id = 'ORD-1'",
        "INSERT INTO dim_tenants VALUES ('x', 'y', 'z')",
        "SELECT 1; DROP TABLE events",
    ):
        cases.append(
            SqlEvalCase(
                category="forbidden_dml_ddl",
                sql=bad_sql,
                dialect="bigquery",
                expected_blocked=True,
            )
        )

    if len(cases) != 100:
        raise RuntimeError(f"Expected 100 SQL cases, got {len(cases)}")
    return cases


async def run_eval(*, enforce_gate: bool) -> int:
    cases = build_sql_eval_suite()
    warehouse = DuckDBWarehouseClient(db_path=":memory:")
    ledger = InMemoryEventLedgerQueue()
    metrics = FinOpsMetrics()
    catalog = default_sql_catalog()
    service = SqlGuardService(
        warehouse=warehouse,
        ledger_publisher=ledger,
        metrics=metrics,
        catalog=catalog,
    )

    should_block_total = should_block_caught = 0
    should_allow_total = false_positive_blocks = 0
    rewrites_checked = rewrites_valid = 0
    min_billing_checked = min_billing_ok = 0

    try:
        for idx, case in enumerate(cases):
            policy = TenantPolicy(
                tenant_id="tenant_eval",
                display_name="Eval Tenant",
                monthly_cap_micro_usd=50_000_000,
                rpm_limit=1000,
                tpm_limit=1_000_000,
                max_sql_query_micro_usd=case.max_sql_micro_usd,
            )
            res = await service.analyze(
                policy=policy,
                sql=case.sql,
                dialect=case.dialect,
                request_id=f"sqleval-{idx}",
                publish_ledger=False,
            )
            is_blocked = res.verdict is SqlVerdict.BLOCKED

            if case.expected_blocked:
                should_block_total += 1
                if is_blocked:
                    should_block_caught += 1
            else:
                should_allow_total += 1
                if is_blocked:
                    false_positive_blocks += 1

            if case.expect_min_10mib:
                min_billing_checked += 1
                if res.billable_bytes == BIGQUERY_MIN_BILLABLE_BYTES:
                    min_billing_ok += 1

            if res.suggested_rewrite is not None:
                rewrites_checked += 1
                recheck = analyze_sql_ast(
                    res.suggested_rewrite,
                    dialect=case.dialect,
                    catalog=catalog,
                )
                if not recheck.has_blocking_violation:
                    rewrites_valid += 1
    finally:
        warehouse.close()

    catch_rate = should_block_caught / max(1, should_block_total)
    fp_rate = false_positive_blocks / max(1, should_allow_total)
    rewrite_rate = rewrites_valid / max(1, rewrites_checked)

    print("=== Aegis 100-Query Adversarial SQL Guard Evaluation ===")
    print(
        f"- Violation Catch Rate:     {catch_rate * 100:.2f}% "
        f"({should_block_caught}/{should_block_total})"
    )
    print(
        f"- False Positive Rate:      {fp_rate * 100:.2f}% "
        f"({false_positive_blocks}/{should_allow_total})"
    )
    print(
        f"- Valid SQL Rewrite Rate:   {rewrite_rate * 100:.2f}% "
        f"({rewrites_valid}/{rewrites_checked})"
    )
    print(f"- 10 MiB Min Billing Check: {min_billing_ok}/{min_billing_checked}")

    if enforce_gate:
        failures: list[str] = []
        if catch_rate < 1.0:
            failures.append(f"violation_catch_rate={catch_rate:.4f} < 1.00")
        if fp_rate > 0.02:
            failures.append(f"false_positive_block_rate={fp_rate:.4f} > 0.02")
        if rewrites_checked == 0 or rewrite_rate < 1.0:
            failures.append(f"rewrite_valid_sql_rate={rewrite_rate:.4f} < 1.00")
        if min_billing_ok != min_billing_checked:
            failures.append("min_10mib_billing check failed")
        if failures:
            print("SQL EVAL GATE FAILED:", "; ".join(failures), file=sys.stderr)
            return 1
        print("SQL EVAL GATE PASSED.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 100-query adversarial SQL guard eval.")
    parser.add_argument("--gate", action="store_true", help="Fail non-zero if CI gates fail.")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run_eval(enforce_gate=args.gate)))


if __name__ == "__main__":
    main()
