"""Deterministic, non-mutating SQL rewrite suggester backed by SQLGlot AST."""

from __future__ import annotations

import re
from datetime import date, timedelta

import sqlglot
from sqlglot import exp

from finops.domain.models import SqlViolation
from finops.domain.sql_guard import (
    SqlTableCatalog,
    TableCatalogEntry,
    analyze_sql_ast,
    default_sql_catalog,
    normalize_sql_dialect,
)

_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_ISO_YEAR_MONTH_RE = re.compile(r"\b(\d{4}-\d{2})\b")
_ISO_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_NON_REWRITABLE_RULES = frozenset({"FORBIDDEN_DML_DDL", "MULTI_STATEMENT_SQL"})
_PARTITION_RULES = frozenset(
    {
        "MISSING_PARTITION_FILTER",
        "NON_SARGABLE_PARTITION_FILTER",
        "OR_DEFEATS_PARTITION_PRUNING",
        "UNBOUNDED_PARTITION_PREDICATE",
    }
)


def _extract_date_range(sql: str, *, col_type: str) -> tuple[str, str]:
    """Infer a half-open [start, end) range literal from date hints in the query."""
    m_date = _ISO_DATE_RE.search(sql)
    if m_date:
        start_d = date.fromisoformat(m_date.group(1))
        end_d = start_d + timedelta(days=1)
    else:
        m_ym = _ISO_YEAR_MONTH_RE.search(sql)
        if m_ym:
            year, month = (int(p) for p in m_ym.group(1).split("-"))
            start_d = date(year, month, 1)
            end_d = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
        else:
            m_year = _ISO_YEAR_RE.search(sql)
            if m_year:
                year = int(m_year.group(1))
                start_d = date(year, 1, 1)
                end_d = date(year + 1, 1, 1)
            else:
                start_d = date(2026, 12, 1)
                end_d = date(2026, 12, 8)

    if col_type == "timestamp":
        return (f"{start_d.isoformat()} 00:00:00", f"{end_d.isoformat()} 00:00:00")
    return (start_d.isoformat(), end_d.isoformat())


def _build_range_predicate(
    *,
    col_ref: str,
    start_lit: str,
    end_lit: str,
) -> exp.Expression:
    col_expr = sqlglot.parse_one(col_ref)
    gte = exp.GTE(this=col_expr.copy(), expression=exp.Literal.string(start_lit))
    lt = exp.LT(this=col_expr.copy(), expression=exp.Literal.string(end_lit))
    return exp.And(this=gte, expression=lt)


def _rewrite_select_stars(
    select: exp.Select,
    *,
    table_entries: list[tuple[str, TableCatalogEntry]],
) -> None:
    new_exprs: list[exp.Expression] = []
    changed = False
    for expr in select.expressions:
        if isinstance(expr, exp.Star):
            changed = True
            for alias, entry in table_entries:
                for col in entry.key_columns:
                    qualifier = alias if len(table_entries) > 1 else ""
                    new_exprs.append(
                        exp.Column(
                            this=exp.to_identifier(col),
                            table=exp.to_identifier(qualifier) if qualifier else None,
                        )
                    )
        elif isinstance(expr, exp.Column) and isinstance(expr.this, exp.Star):
            target_alias = expr.table.lower()
            matched = [
                (alias, entry)
                for alias, entry in table_entries
                if alias == target_alias or entry.table_name == target_alias
            ]
            if matched:
                changed = True
                for alias, entry in matched:
                    for col in entry.key_columns:
                        new_exprs.append(
                            exp.Column(
                                this=exp.to_identifier(col),
                                table=exp.to_identifier(alias),
                            )
                        )
            else:
                new_exprs.append(expr)
        else:
            new_exprs.append(expr)

    if changed and new_exprs:
        select.set("expressions", new_exprs)


def _rewrite_cross_joins(select: exp.Select, *, left_alias: str) -> None:
    for join in select.args.get("joins") or []:
        if not isinstance(join, exp.Join):
            continue
        kind = (join.kind or "").upper()
        has_on = join.args.get("on") is not None
        has_using = bool(join.args.get("using"))
        if kind == "CROSS" or (not has_on and not has_using and kind != "NATURAL"):
            right_alias = (
                (join.this.alias or join.this.name) if isinstance(join.this, exp.Table) else "rhs"
            )
            join.set("kind", "INNER")
            join.set(
                "on",
                exp.EQ(
                    this=exp.Column(
                        this=exp.to_identifier("tenant_id"),
                        table=exp.to_identifier(left_alias),
                    ),
                    expression=exp.Column(
                        this=exp.to_identifier("tenant_id"),
                        table=exp.to_identifier(right_alias),
                    ),
                ),
            )


def _strip_bad_partition_predicates(
    expr: exp.Expression,
    *,
    partition_col: str,
) -> exp.Expression | None:
    """Remove non-sargable/unbounded leaf conjuncts on partition_col before inserting range."""
    if isinstance(expr, exp.And):
        left = _strip_bad_partition_predicates(expr.left, partition_col=partition_col)
        right = _strip_bad_partition_predicates(expr.right, partition_col=partition_col)
        if left is None:
            return right
        if right is None:
            return left
        return exp.And(this=left, expression=right)

    cols = {c.name.lower() for c in expr.find_all(exp.Column)}
    if partition_col.lower() in cols and not isinstance(expr, exp.Or):
        return None
    if isinstance(expr, exp.Or) and partition_col.lower() in cols:
        return exp.Paren(this=expr)
    return expr


def suggest_safe_rewrite(
    sql: str,
    *,
    dialect: str = "bigquery",
    violations: tuple[SqlViolation, ...],
    catalog: SqlTableCatalog | None = None,
) -> tuple[str | None, float]:
    """Generate a non-mutating, SQLGlot-validated safe SQL rewrite and savings estimate."""
    if not violations:
        return None, 0.0
    if any(v.rule_id in _NON_REWRITABLE_RULES for v in violations):
        return None, 0.0

    read_dialect = normalize_sql_dialect(dialect)
    effective_catalog = catalog if catalog is not None else default_sql_catalog()
    root = sqlglot.parse_one(sql, read=read_dialect or None)
    cte_names = {cte.alias_or_name.lower() for cte in root.find_all(exp.CTE) if cte.alias_or_name}

    violated_rules = {v.rule_id for v in violations}
    violated_partition_tables = {
        v.table.lower() for v in violations if v.rule_id in _PARTITION_RULES and v.table is not None
    }

    for select in root.find_all(exp.Select):
        sources: list[exp.Table] = []
        from_clause = select.args.get("from_") or select.args.get("from")
        if isinstance(from_clause, exp.From) and isinstance(from_clause.this, exp.Table):
            sources.append(from_clause.this)
        for join in select.args.get("joins") or []:
            if isinstance(join, exp.Join) and isinstance(join.this, exp.Table):
                sources.append(join.this)

        table_entries: list[tuple[str, TableCatalogEntry]] = []
        for tbl in sources:
            bare = tbl.name.lower()
            if bare in cte_names:
                continue
            entry = effective_catalog.lookup(bare)
            if entry is not None:
                alias = (tbl.alias or tbl.name).lower()
                table_entries.append((alias, entry))

        if "SELECT_STAR_WIDE_TABLE" in violated_rules and table_entries:
            _rewrite_select_stars(select, table_entries=table_entries)

        if "CARTESIAN_CROSS_JOIN" in violated_rules and sources:
            left_alias = sources[0].alias or sources[0].name
            _rewrite_cross_joins(select, left_alias=left_alias)

        for alias, entry in table_entries:
            if entry.partition_col is None or entry.table_name not in violated_partition_tables:
                continue
            start_lit, end_lit = _extract_date_range(sql, col_type=entry.partition_col_type)
            col_ref = (
                f"{alias}.{entry.partition_col}" if len(table_entries) > 1 else entry.partition_col
            )
            range_pred = _build_range_predicate(
                col_ref=col_ref,
                start_lit=start_lit,
                end_lit=end_lit,
            )
            where_clause = select.args.get("where")
            if isinstance(where_clause, exp.Where) and where_clause.this is not None:
                cleaned = _strip_bad_partition_predicates(
                    where_clause.this,
                    partition_col=entry.partition_col,
                )
                combined = (
                    exp.And(this=cleaned, expression=range_pred)
                    if cleaned is not None
                    else range_pred
                )
                select.set("where", exp.Where(this=combined))
            else:
                select.set("where", exp.Where(this=range_pred))

    rewritten_sql = root.sql(dialect=read_dialect or None)

    # Self-verify rewritten SQL parses and has zero blocking policy violations
    verification = analyze_sql_ast(rewritten_sql, dialect=dialect, catalog=effective_catalog)
    if verification.has_blocking_violation:
        return None, 0.0

    savings_pct = 95.0 if (violated_rules & _PARTITION_RULES) else 65.0
    if "CARTESIAN_CROSS_JOIN" in violated_rules:
        savings_pct = 98.0
    return rewritten_sql, savings_pct
