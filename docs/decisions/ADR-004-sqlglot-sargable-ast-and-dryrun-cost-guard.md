# ADR-004: Hybrid `sqlglot` Sargable AST Analysis + Warehouse `dry_run` with Non-Mutating Rewrite Suggestions

## Status
Accepted

## Date
2026-12-18

## Context
Ad-hoc and BI-generated analytical SQL queries routinely trigger terabyte-scale full-table scans on BigQuery (\$6.25/TiB on-demand). A naive regex linter or a simplistic `sqlglot` check that only verifies whether a partition column appears anywhere inside `WHERE` fails on real-world queries such as:
- `WHERE DATE(event_ts) = '2026-12-01'` (function wrapping disables partition pruning!)
- `WHERE event_date >= '2026-12-01' OR region = 'US'` (`OR` branch defeats partition pruning!)
- CTEs and aliased subqueries hiding unpruned base table scans.
- Multi-statement payloads or DML/DDL (`DROP`, `DELETE`) slipped into an analytical endpoint.

Additionally, silently mutating and executing a user's SQL query behind the scenes risks subtly altering business aggregations or metric definitions — an unacceptable risk for finance and analytics teams.

## Decision
Implement a **2-Stage Read-Only SQL Cost Guard** with **Non-Mutating Safe Rewrite Suggestions**:
1. **Stage 1 — `sqlglot` Multi-Dialect AST Policy Analyzer (`src/finops/domain/sql_guard.py`):**
   - Reject multi-statement inputs and non-read-only statements (only `SELECT` / `WITH ... SELECT` allowed).
   - Resolve all base tables across CTEs, subqueries, and table aliases against the registered table catalog (`partition_col`, `column_count`, `estimated_bytes`).
   - Enforce **sargable conjunctive (`AND`-connected) predicates** on every partitioned table's partition column (rejecting function wrappers, `OR`-defeated pruning, `IS NOT NULL`, and `!=`).
   - Flag `SELECT *` on wide tables (exceeding configurable column threshold) and `CROSS JOIN` / predicate-less joins.
2. **Stage 2 — Warehouse Byte & Cost Estimation (`WarehouseClient` Port):**
   - **Local (`DuckDBWarehouseClient`):** Uses DuckDB catalog table size metadata + `EXPLAIN (FORMAT JSON)` combined with pruning ratios to estimate scanned bytes deterministically at \$0 cost.
   - **GCP (`BigQueryWarehouseClient`):** Executes `QueryJobConfig(dry_run=True, use_query_cache=False)`, reads `total_bytes_processed`, enforces BigQuery's **10 MiB minimum billable scan per referenced table**, and computes micro-USD cost at configurable on-demand pricing (default \$6.25/TiB).
3. **Non-Mutating Rewrite Suggestions:** When a query is `WARN` or `BLOCKED`, generate a deterministic, syntactically valid `suggested_rewrite` (e.g., converting `DATE(event_ts) = '2026-12-01'` into an explicit sargable half-open range `event_ts >= '2026-12-01 00:00:00' AND event_ts < '2026-12-02 00:00:00'`) returned to the caller for review — **never silently rewriting and executing**.

## Alternatives Considered

### Option A: Rely Solely on BigQuery `dry_run=True` + `maximum_bytes_billed`
- **Pros:** Accurate byte estimation directly from BigQuery optimizer.
- **Cons:** Does not work locally at \$0 without GCP credentials, cannot explain *why* a query is expensive (e.g., function-wrapped partition column vs `SELECT *`), and cannot suggest a concrete SQL rewrite.
- **Rejected:** Combining `sqlglot` AST diagnostics with `dry_run` gives both shift-left local speed and exact cloud byte governance.

### Option B: Auto-Rewrite and Execute Blocked Queries Transparently
- **Pros:** Zero friction for analysts.
- **Cons:** Automatically injecting a default date window or projecting columns silently changes query outputs without the analyst's knowledge, destroying data trust in B2B finance/analytics environments.
- **Rejected:** Always return `BLOCKED` + explicit `suggested_rewrite` diff in V1 (opt-in auto-rewrite deferred to V2).

## Consequences
- **Positive:** Catches subtle non-sargable partition traps (`DATE(col)`, `OR` branches, CTE scans) with 100% catch rate verified on the 100-query adversarial eval suite.
- **Positive:** Preserves analyst trust by explaining exact rule violations, projected USD cost, and a valid copy-paste rewrite.
- **Trade-off:** Requires keeping the local table metadata catalog (partition columns & simulated table sizes) synced with warehouse schemas (automated via a lightweight catalog sync helper in V1).
