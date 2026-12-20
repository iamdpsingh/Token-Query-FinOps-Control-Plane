"""Pure SQLGlot AST policy engine for read-only enforcement and partition pruning."""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from finops.domain.errors import InvalidRequestError
from finops.domain.models import SqlViolation, SqlViolationSeverity

_DIALECT_ALIASES: dict[str, str] = {
    "bigquery": "bigquery",
    "bq": "bigquery",
    "duckdb": "duckdb",
    "postgres": "postgres",
    "postgresql": "postgres",
    "snowflake": "snowflake",
    "ansi": "",
}

_FORBIDDEN_DML_DDL_TYPES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Alter,
    exp.Create,
    exp.Merge,
    exp.Command,
    exp.TruncateTable,
)

_SARGABLE_PREDICATE_TYPES: tuple[type[exp.Expression], ...] = (
    exp.EQ,
    exp.GT,
    exp.GTE,
    exp.LT,
    exp.LTE,
    exp.Between,
    exp.In,
)


@dataclass(frozen=True, slots=True)
class TableCatalogEntry:
    """Metadata used for AST policy checks and local scan-byte estimation."""

    table_name: str
    partition_col: str | None
    partition_col_type: str
    column_count: int
    key_columns: tuple[str, ...]
    full_scan_bytes: int
    pruned_scan_ratio: float = 0.02


class SqlTableCatalog:
    """In-memory table metadata catalog supporting qualified and unqualified lookups."""

    def __init__(self, entries: list[TableCatalogEntry]) -> None:
        self._by_name: dict[str, TableCatalogEntry] = {e.table_name.lower(): e for e in entries}

    def lookup(self, table_name: str) -> TableCatalogEntry | None:
        normalized = table_name.strip("`\"' ").lower()
        if normalized in self._by_name:
            return self._by_name[normalized]
        bare = normalized.split(".")[-1]
        return self._by_name.get(bare)

    def all_entries(self) -> tuple[TableCatalogEntry, ...]:
        return tuple(self._by_name.values())


def default_sql_catalog() -> SqlTableCatalog:
    """Default FinOps & analytics table catalog for local DuckDB and BigQuery dry runs."""
    gib = 1024**3
    mib = 1024**2
    return SqlTableCatalog(
        [
            TableCatalogEntry(
                table_name="events",
                partition_col="event_ts",
                partition_col_type="timestamp",
                column_count=48,
                key_columns=("event_id", "tenant_id", "event_type", "event_ts"),
                full_scan_bytes=500 * gib,
                pruned_scan_ratio=0.015,
            ),
            TableCatalogEntry(
                table_name="billing_line_items",
                partition_col="usage_date",
                partition_col_type="date",
                column_count=42,
                key_columns=(
                    "line_item_id",
                    "tenant_id",
                    "service_name",
                    "cost_micro_usd",
                    "usage_date",
                ),
                full_scan_bytes=240 * gib,
                pruned_scan_ratio=0.02,
            ),
            TableCatalogEntry(
                table_name="orders",
                partition_col="order_date",
                partition_col_type="date",
                column_count=18,
                key_columns=("order_id", "tenant_id", "status", "total_micro_usd", "order_date"),
                full_scan_bytes=40 * gib,
                pruned_scan_ratio=0.025,
            ),
            TableCatalogEntry(
                table_name="raw_llm_events",
                partition_col="event_ts",
                partition_col_type="timestamp",
                column_count=20,
                key_columns=("event_id", "tenant_id", "routed_model", "cost_micro_usd", "event_ts"),
                full_scan_bytes=256 * mib,
                pruned_scan_ratio=0.05,
            ),
            TableCatalogEntry(
                table_name="raw_sql_events",
                partition_col="event_ts",
                partition_col_type="timestamp",
                column_count=14,
                key_columns=("event_id", "tenant_id", "verdict", "estimated_micro_usd", "event_ts"),
                full_scan_bytes=128 * mib,
                pruned_scan_ratio=0.05,
            ),
            TableCatalogEntry(
                table_name="dim_tenants",
                partition_col=None,
                partition_col_type="none",
                column_count=6,
                key_columns=("tenant_id", "display_name", "plan_tier"),
                full_scan_bytes=2 * mib,
                pruned_scan_ratio=1.0,
            ),
        ]
    )


@dataclass(frozen=True, slots=True)
class SqlAstAnalysis:
    dialect: str
    referenced_tables: tuple[str, ...]
    pruned_tables: tuple[str, ...]
    violations: tuple[SqlViolation, ...]

    @property
    def has_blocking_violation(self) -> bool:
        return any(v.severity is SqlViolationSeverity.BLOCK for v in self.violations)


def normalize_sql_dialect(dialect: str) -> str:
    key = dialect.strip().lower()
    if key not in _DIALECT_ALIASES:
        raise InvalidRequestError(
            f"Unsupported SQL dialect '{dialect}'",
            details={"supported_dialects": sorted(_DIALECT_ALIASES.keys())},
        )
    return _DIALECT_ALIASES[key]


def _unwrap_parens(node: exp.Expression) -> exp.Expression:
    curr = node
    while isinstance(curr, exp.Paren):
        curr = curr.this
    return curr


def _split_conjuncts(node: exp.Expression) -> list[exp.Expression]:
    node = _unwrap_parens(node)
    if isinstance(node, exp.And):
        return _split_conjuncts(node.left) + _split_conjuncts(node.right)
    return [node]


def _matches_partition_col(
    col: exp.Column,
    *,
    partition_col: str,
    table_aliases: set[str],
) -> bool:
    if col.name.lower() != partition_col.lower():
        return False
    qualifier = col.table.lower()
    return qualifier == "" or qualifier in table_aliases


def _contains_partition_col(
    expr: exp.Expression,
    *,
    partition_col: str,
    table_aliases: set[str],
) -> bool:
    return any(
        _matches_partition_col(col, partition_col=partition_col, table_aliases=table_aliases)
        for col in expr.find_all(exp.Column)
    )


def _is_bare_partition_col(
    expr: exp.Expression,
    *,
    partition_col: str,
    table_aliases: set[str],
) -> bool:
    unwrapped = _unwrap_parens(expr)
    return isinstance(unwrapped, exp.Column) and _matches_partition_col(
        unwrapped,
        partition_col=partition_col,
        table_aliases=table_aliases,
    )


def _is_constant_bound(expr: exp.Expression, *, table_aliases: set[str]) -> bool:
    """True when the comparison RHS does not reference a column on the partitioned table."""
    for col in expr.find_all(exp.Column):
        qualifier = col.table.lower()
        if qualifier == "" or qualifier in table_aliases:
            return False
    return True


def _is_sargable_conjunct(
    conjunct: exp.Expression,
    *,
    partition_col: str,
    table_aliases: set[str],
) -> bool:
    node = _unwrap_parens(conjunct)
    if isinstance(node, (exp.Or, exp.Not, exp.NEQ, exp.Is, exp.Like, exp.ILike)):
        return False
    if not isinstance(node, _SARGABLE_PREDICATE_TYPES):
        return False

    if isinstance(node, exp.Between):
        if not _is_bare_partition_col(
            node.this, partition_col=partition_col, table_aliases=table_aliases
        ):
            return False
        low = node.args.get("low")
        high = node.args.get("high")
        return (
            isinstance(low, exp.Expression)
            and isinstance(high, exp.Expression)
            and _is_constant_bound(low, table_aliases=table_aliases)
            and _is_constant_bound(high, table_aliases=table_aliases)
        )

    if isinstance(node, exp.In):
        if not _is_bare_partition_col(
            node.this, partition_col=partition_col, table_aliases=table_aliases
        ):
            return False
        return bool(node.expressions) and all(
            _is_constant_bound(item, table_aliases=table_aliases) for item in node.expressions
        )

    # Binary comparisons: EQ, GT, GTE, LT, LTE
    if not isinstance(node, exp.Binary):
        return False
    left = node.left
    right = node.right
    if _is_bare_partition_col(left, partition_col=partition_col, table_aliases=table_aliases):
        return _is_constant_bound(right, table_aliases=table_aliases)
    if _is_bare_partition_col(right, partition_col=partition_col, table_aliases=table_aliases):
        return _is_constant_bound(left, table_aliases=table_aliases)
    return False


def _classify_non_pruned_where(
    conjuncts: list[exp.Expression],
    *,
    table_name: str,
    partition_col: str,
    table_aliases: set[str],
) -> SqlViolation:
    for conjunct in conjuncts:
        node = _unwrap_parens(conjunct)
        if not _contains_partition_col(
            node, partition_col=partition_col, table_aliases=table_aliases
        ):
            continue
        if isinstance(node, exp.Or):
            return SqlViolation(
                rule_id="OR_DEFEATS_PARTITION_PRUNING",
                severity=SqlViolationSeverity.BLOCK,
                table=table_name,
                column=partition_col,
                message=(
                    f"OR predicate on '{table_name}.{partition_col}' defeats warehouse "
                    "partition pruning; rewrite with a conjunctive AND partition filter."
                ),
            )
        if isinstance(node, (exp.NEQ, exp.Is, exp.Not)):
            return SqlViolation(
                rule_id="UNBOUNDED_PARTITION_PREDICATE",
                severity=SqlViolationSeverity.BLOCK,
                table=table_name,
                column=partition_col,
                message=(
                    f"Unbounded predicate (!=, IS NOT NULL, NOT) on "
                    f"'{table_name}.{partition_col}' cannot prune partitions."
                ),
            )
        return SqlViolation(
            rule_id="NON_SARGABLE_PARTITION_FILTER",
            severity=SqlViolationSeverity.BLOCK,
            table=table_name,
            column=partition_col,
            message=(
                f"Function-wrapped or non-sargable predicate on "
                f"'{table_name}.{partition_col}' prevents partition pruning; "
                "use a bare half-open range (>= and <) directly on the partition column."
            ),
        )

    return SqlViolation(
        rule_id="MISSING_PARTITION_FILTER",
        severity=SqlViolationSeverity.BLOCK,
        table=table_name,
        column=partition_col,
        message=(
            f"Partitioned table '{table_name}' requires a conjunctive sargable filter "
            f"on partition column '{partition_col}'."
        ),
    )


def _select_direct_tables(
    select: exp.Select,
    *,
    cte_names: set[str],
) -> list[tuple[exp.Table, str, str]]:
    """Return (Table, canonical_bare_name, alias_or_name) directly in FROM/JOIN of a SELECT."""
    found: list[tuple[exp.Table, str, str]] = []
    sources: list[exp.Expression] = []
    from_clause = select.args.get("from_") or select.args.get("from")
    if isinstance(from_clause, exp.From) and from_clause.this is not None:
        sources.append(from_clause.this)
    for join in select.args.get("joins") or []:
        if isinstance(join, exp.Join) and join.this is not None:
            sources.append(join.this)

    for src in sources:
        if isinstance(src, exp.Table):
            bare = src.name.lower()
            if not bare or bare in cte_names:
                continue
            alias = (src.alias or src.name).lower()
            found.append((src, bare, alias))
    return found


def _has_where_join_predicate(select: exp.Select, aliases: set[str]) -> bool:
    """Check if an implicit comma join has an equality predicate linking >=2 distinct tables."""
    where_clause = select.args.get("where")
    if not isinstance(where_clause, exp.Where) or where_clause.this is None:
        return False
    for eq in where_clause.this.find_all(exp.EQ):
        left_cols = [c for c in eq.left.find_all(exp.Column) if c.table]
        right_cols = [c for c in eq.right.find_all(exp.Column) if c.table]
        for lc in left_cols:
            for rc in right_cols:
                lt = lc.table.lower()
                rt = rc.table.lower()
                if lt != rt and lt in aliases and rt in aliases:
                    return True
    return False


def analyze_sql_ast(
    sql: str,
    *,
    dialect: str = "bigquery",
    catalog: SqlTableCatalog | None = None,
) -> SqlAstAnalysis:
    """Parse SQL with SQLGlot and enforce read-only, pruning, star, and join policies."""
    if not sql or not sql.strip():
        raise InvalidRequestError("SQL query must not be empty")

    read_dialect = normalize_sql_dialect(dialect)
    effective_catalog = catalog if catalog is not None else default_sql_catalog()

    try:
        parsed = [
            stmt for stmt in sqlglot.parse(sql, read=read_dialect or None) if stmt is not None
        ]
    except ParseError as exc:
        raise InvalidRequestError(
            f"SQL syntax error for dialect '{dialect}': {exc}",
            details={"dialect": dialect},
        ) from exc

    if not parsed:
        raise InvalidRequestError("SQL query contains no executable statement")

    if len(parsed) > 1:
        return SqlAstAnalysis(
            dialect=dialect,
            referenced_tables=(),
            pruned_tables=(),
            violations=(
                SqlViolation(
                    rule_id="MULTI_STATEMENT_SQL",
                    severity=SqlViolationSeverity.BLOCK,
                    table=None,
                    column=None,
                    message="Multi-statement SQL payloads are forbidden.",
                ),
            ),
        )

    root = parsed[0]
    if not isinstance(root, exp.Query) or any(
        isinstance(node, _FORBIDDEN_DML_DDL_TYPES) for node in root.walk()
    ):
        return SqlAstAnalysis(
            dialect=dialect,
            referenced_tables=(),
            pruned_tables=(),
            violations=(
                SqlViolation(
                    rule_id="FORBIDDEN_DML_DDL",
                    severity=SqlViolationSeverity.BLOCK,
                    table=None,
                    column=None,
                    message="Only read-only SELECT queries are permitted; DML/DDL is blocked.",
                ),
            ),
        )

    cte_names = {cte.alias_or_name.lower() for cte in root.find_all(exp.CTE) if cte.alias_or_name}
    referenced_tables: list[str] = []
    pruned_tables: set[str] = set()
    violations: list[SqlViolation] = []

    for select in root.find_all(exp.Select):
        direct_tables = _select_direct_tables(select, cte_names=cte_names)
        select_aliases = {alias for _, _, alias in direct_tables} | {
            bare for _, bare, _ in direct_tables
        }

        for _, bare, _ in direct_tables:
            if bare not in referenced_tables:
                referenced_tables.append(bare)

        # 1. Cross join / Cartesian explosion detection
        for join in select.args.get("joins") or []:
            if not isinstance(join, exp.Join):
                continue
            kind = (join.kind or "").upper()
            has_on = join.args.get("on") is not None
            has_using = bool(join.args.get("using"))
            is_natural = kind == "NATURAL"
            is_cross = kind == "CROSS"
            is_cartesian = (
                is_cross or (not has_on and not has_using and not is_natural)
            ) and not _has_where_join_predicate(select, select_aliases)
            if is_cartesian:
                right_name = join.this.name.lower() if isinstance(join.this, exp.Table) else None
                violations.append(
                    SqlViolation(
                        rule_id="CARTESIAN_CROSS_JOIN",
                        severity=SqlViolationSeverity.BLOCK,
                        table=right_name,
                        column=None,
                        message=(
                            "Cartesian CROSS JOIN or predicate-less join is blocked to prevent "
                            "quadratic scan explosion; add an explicit JOIN ... ON predicate."
                        ),
                    )
                )

        # 2. SELECT * on wide tables (ignoring COUNT(*))
        direct_stars = [
            expr
            for expr in select.expressions
            if isinstance(expr, exp.Star)
            or (isinstance(expr, exp.Column) and isinstance(expr.this, exp.Star))
        ]
        if direct_stars:
            for _, bare, alias in direct_tables:
                entry = effective_catalog.lookup(bare)
                if entry is None or entry.column_count <= 10:
                    continue
                applies = any(
                    isinstance(star, exp.Star)
                    or (
                        isinstance(star, exp.Column)
                        and (not star.table or star.table.lower() in {alias, bare})
                    )
                    for star in direct_stars
                )
                if applies:
                    severity = (
                        SqlViolationSeverity.BLOCK
                        if entry.column_count >= 30
                        else SqlViolationSeverity.WARN
                    )
                    violations.append(
                        SqlViolation(
                            rule_id="SELECT_STAR_WIDE_TABLE",
                            severity=severity,
                            table=entry.table_name,
                            column="*",
                            message=(
                                f"SELECT * on wide columnar table '{entry.table_name}' "
                                f"({entry.column_count} columns) scans unnecessary data; "
                                "project only needed columns."
                            ),
                        )
                    )

        # 3. Partition pruning enforcement for partitioned base tables
        where_clause = select.args.get("where")
        conjuncts: list[exp.Expression] = []
        if isinstance(where_clause, exp.Where) and where_clause.this is not None:
            conjuncts.extend(_split_conjuncts(where_clause.this))
        for join in select.args.get("joins") or []:
            if isinstance(join, exp.Join) and isinstance(join.args.get("on"), exp.Expression):
                conjuncts.extend(_split_conjuncts(join.args["on"]))

        for _, bare, alias in direct_tables:
            entry = effective_catalog.lookup(bare)
            if entry is None or entry.partition_col is None:
                continue
            aliases = {bare, alias}
            if any(
                _is_sargable_conjunct(c, partition_col=entry.partition_col, table_aliases=aliases)
                for c in conjuncts
            ):
                pruned_tables.add(entry.table_name)
                continue

            violations.append(
                _classify_non_pruned_where(
                    conjuncts,
                    table_name=entry.table_name,
                    partition_col=entry.partition_col,
                    table_aliases=aliases,
                )
            )

    return SqlAstAnalysis(
        dialect=dialect,
        referenced_tables=tuple(referenced_tables),
        pruned_tables=tuple(sorted(pruned_tables)),
        violations=tuple(violations),
    )
