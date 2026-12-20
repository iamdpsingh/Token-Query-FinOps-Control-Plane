"""Unit tests for SQLGlot AST policy guard and deterministic safe SQL rewriter."""

from __future__ import annotations

import pytest

from finops.domain.errors import InvalidRequestError
from finops.domain.models import SqlViolationSeverity
from finops.domain.sql_guard import analyze_sql_ast, default_sql_catalog
from finops.domain.sql_rewriter import suggest_safe_rewrite


def test_valid_pruned_query_and_cte_pass_with_zero_violations() -> None:
    sql = """
    WITH scoped AS (
        SELECT event_id, tenant_id, event_ts
        FROM analytics.events e
        WHERE e.event_ts >= '2026-12-01 00:00:00'
          AND e.event_ts < '2026-12-02 00:00:00'
          AND e.tenant_id = 'tenant_a'
    )
    SELECT tenant_id, COUNT(*) AS cnt
    FROM scoped
    GROUP BY tenant_id
    """
    analysis = analyze_sql_ast(sql, dialect="bigquery")
    assert analysis.referenced_tables == ("events",)
    assert analysis.pruned_tables == ("events",)
    assert analysis.violations == ()
    assert analysis.has_blocking_violation is False


def test_missing_partition_filter_blocked_and_rewritten_safely() -> None:
    sql = "SELECT event_id, tenant_id FROM events WHERE tenant_id = 'tenant_a'"
    analysis = analyze_sql_ast(sql, dialect="bigquery")

    assert analysis.has_blocking_violation is True
    assert any(v.rule_id == "MISSING_PARTITION_FILTER" for v in analysis.violations)

    rewrite, savings = suggest_safe_rewrite(sql, dialect="bigquery", violations=analysis.violations)
    assert rewrite is not None
    assert savings >= 90.0
    recheck = analyze_sql_ast(rewrite, dialect="bigquery")
    assert recheck.has_blocking_violation is False
    assert "events" in recheck.pruned_tables


def test_non_sargable_date_wrapper_and_or_defeat_caught_and_rewritten() -> None:
    non_sargable = (
        "SELECT event_id FROM events WHERE DATE(event_ts) = '2026-12-05' AND tenant_id = 't1'"
    )
    res1 = analyze_sql_ast(non_sargable, dialect="bigquery")
    assert any(v.rule_id == "NON_SARGABLE_PARTITION_FILTER" for v in res1.violations)
    rw1, _ = suggest_safe_rewrite(non_sargable, dialect="bigquery", violations=res1.violations)
    assert rw1 is not None
    assert "2026-12-05 00:00:00" in rw1
    assert "2026-12-06 00:00:00" in rw1
    assert analyze_sql_ast(rw1, dialect="bigquery").has_blocking_violation is False

    or_trap = "SELECT order_id FROM orders WHERE order_date = '2026-12-05' OR status = 'pending'"
    res2 = analyze_sql_ast(or_trap, dialect="bigquery")
    assert any(v.rule_id == "OR_DEFEATS_PARTITION_PRUNING" for v in res2.violations)
    rw2, _ = suggest_safe_rewrite(or_trap, dialect="bigquery", violations=res2.violations)
    assert rw2 is not None
    assert analyze_sql_ast(rw2, dialect="bigquery").has_blocking_violation is False

    unbounded = "SELECT event_id FROM events WHERE event_ts IS NOT NULL"
    res3 = analyze_sql_ast(unbounded, dialect="bigquery")
    assert any(v.rule_id == "UNBOUNDED_PARTITION_PREDICATE" for v in res3.violations)


def test_select_star_and_cross_join_caught_and_rewritten() -> None:
    star_wide = (
        "SELECT * FROM events WHERE event_ts >= '2026-12-01 00:00:00' "
        "AND event_ts < '2026-12-02 00:00:00'"
    )
    res_star = analyze_sql_ast(star_wide, dialect="bigquery")
    assert any(
        v.rule_id == "SELECT_STAR_WIDE_TABLE" and v.severity is SqlViolationSeverity.BLOCK
        for v in res_star.violations
    )
    rw_star, _ = suggest_safe_rewrite(star_wide, dialect="bigquery", violations=res_star.violations)
    assert rw_star is not None
    assert "*" not in rw_star
    assert analyze_sql_ast(rw_star, dialect="bigquery").violations == ()

    # Narrow unpartitioned dimension table allows SELECT *
    res_dim = analyze_sql_ast("SELECT * FROM dim_tenants", dialect="duckdb")
    assert res_dim.violations == ()

    # Cross join blocked and rewritten into explicit INNER JOIN
    cross_sql = (
        "SELECT e.event_id, d.display_name "
        "FROM events e CROSS JOIN dim_tenants d "
        "WHERE e.event_ts >= '2026-12-01 00:00:00' AND e.event_ts < '2026-12-02 00:00:00'"
    )
    res_cross = analyze_sql_ast(cross_sql, dialect="bigquery")
    assert any(v.rule_id == "CARTESIAN_CROSS_JOIN" for v in res_cross.violations)
    rw_cross, savings = suggest_safe_rewrite(
        cross_sql, dialect="bigquery", violations=res_cross.violations
    )
    assert rw_cross is not None
    assert savings == 98.0
    assert analyze_sql_ast(rw_cross, dialect="bigquery").has_blocking_violation is False


def test_dml_ddl_multi_statement_and_invalid_inputs() -> None:
    for bad_sql, expected_rule in [
        ("DROP TABLE events", "FORBIDDEN_DML_DDL"),
        ("DELETE FROM orders WHERE order_id = '1'", "FORBIDDEN_DML_DDL"),
        ("SELECT 1; DROP TABLE events", "MULTI_STATEMENT_SQL"),
    ]:
        res = analyze_sql_ast(bad_sql, dialect="bigquery")
        assert res.has_blocking_violation is True
        assert res.violations[0].rule_id == expected_rule
        rw, savings = suggest_safe_rewrite(bad_sql, dialect="bigquery", violations=res.violations)
        assert rw is None
        assert savings == 0.0

    with pytest.raises(InvalidRequestError):
        analyze_sql_ast("   ", dialect="bigquery")
    with pytest.raises(InvalidRequestError):
        analyze_sql_ast("SELECT 1", dialect="oracle_unsupported")
    with pytest.raises(InvalidRequestError):
        analyze_sql_ast("SELECT FROM WHERE (()", dialect="bigquery")

    assert len(default_sql_catalog().all_entries()) >= 5


def test_between_in_comma_join_qualified_star_and_month_year_rewrites() -> None:
    # BETWEEN and IN predicates on bare partition columns are sargable
    q_between = "SELECT order_id FROM orders WHERE order_date BETWEEN '2026-12-01' AND '2026-12-07'"
    assert analyze_sql_ast(q_between, dialect="bigquery").violations == ()

    q_in = "SELECT order_id FROM orders WHERE order_date IN ('2026-12-01', '2026-12-02')"
    assert analyze_sql_ast(q_in, dialect="bigquery").violations == ()

    q_reversed = "SELECT order_id FROM orders WHERE '2026-12-01' <= order_date"
    assert analyze_sql_ast(q_reversed, dialect="bigquery").violations == ()

    # Implicit comma join WITH equality predicate is allowed, WITHOUT is blocked
    q_comma_ok = (
        "SELECT o.order_id, d.display_name "
        "FROM orders o, dim_tenants d "
        "WHERE o.tenant_id = d.tenant_id AND o.order_date >= '2026-12-01'"
    )
    assert analyze_sql_ast(q_comma_ok, dialect="bigquery").violations == ()

    q_comma_bad = (
        "SELECT o.order_id, d.display_name "
        "FROM orders o, dim_tenants d "
        "WHERE o.order_date >= '2026-12-01'"
    )
    assert any(
        v.rule_id == "CARTESIAN_CROSS_JOIN"
        for v in analyze_sql_ast(q_comma_bad, dialect="bigquery").violations
    )

    # Qualified star rewrite + YYYY-MM and YYYY date hints
    q_qstar = "SELECT e.* FROM analytics.events e WHERE CAST(e.event_ts AS STRING) LIKE '2026-12%'"
    res_qstar = analyze_sql_ast(q_qstar, dialect="bigquery")
    rw_qstar, _ = suggest_safe_rewrite(q_qstar, dialect="bigquery", violations=res_qstar.violations)
    assert rw_qstar is not None
    assert "2027-01-01 00:00:00" in rw_qstar
    assert analyze_sql_ast(rw_qstar, dialect="bigquery").has_blocking_violation is False

    q_year = (
        "SELECT usage_date, cost_micro_usd FROM billing_line_items "
        "WHERE EXTRACT(YEAR FROM usage_date) = 2026"
    )
    res_year = analyze_sql_ast(q_year, dialect="bigquery")
    rw_year, _ = suggest_safe_rewrite(q_year, dialect="bigquery", violations=res_year.violations)
    assert rw_year is not None
    assert "2026-01-01" in rw_year
    assert "2027-01-01" in rw_year
    assert analyze_sql_ast(rw_year, dialect="bigquery").has_blocking_violation is False
