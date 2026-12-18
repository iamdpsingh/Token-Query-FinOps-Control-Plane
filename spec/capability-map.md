# Capability Map: Token & Query FinOps Control Plane (V1)

> **Status:** Proposed — Pending Human Approval before code implementation begins (per `spec-driven-development` Phase 0).

## 1. Module Decomposition (Acyclic DAG)

Project 1 bundles six independently testable capabilities with distinct data ownership, latency profiles, and failure modes. Decomposing them up front prevents circular dependencies and lets downstream tasks load focused context.

| Module ID | Responsibility | Owned Data / Interfaces | Depends On |
|---|---|---|---|
| `core-contracts` | Pure domain entities, micro-USD money math, versioned model pricing catalog, structured error types, Hexagonal `Protocol` ports (`LLMProvider`, `EmbeddingProvider`, `SemanticCacheStore`, `BudgetStore`, `WarehouseClient`, `EventLedgerPublisher`, `SecretVault`), and `CLOUD_PROVIDER` DI container contract. | `src/finops/domain/*`, `src/finops/ports/*`, `model_pricing_catalog` | — |
| `budget-and-ratelimit` | Multi-tenant API key authentication (SHA-256 hashed keys, prefix `fcp_live_`), sliding-window RPM/TPM rate limiter (Redis Lua), atomic **Reserve-Execute-Reconcile** monthly hard spend caps (Redis Lua + Postgres durability), idempotency key store, and per-tenant fail-open/fail-closed policy enforcement. | `tenants`, `api_keys`, `budget_reservations`, `idempotency_keys`, Redis keys `rl:*` / `budget:*` | `core-contracts` |
| `semantic-cache` | Tenant-isolated semantic caching (`pgvector` HNSW index + Redis exact-match L1 hot cache), local CPU ONNX embeddings (FastEmbed `BAAI/bge-small-en-v1.5`), deterministic **Entity / Temporal / Numeric / Negation Guard**, Redis single-flight coalescing lock (anti-stampede), and TTL/purge controls. | `semantic_cache_entries` (`pgvector`), Redis keys `l1cache:*` / `sf:*` | `core-contracts` |
| `llm-gateway` | OpenAI/Vertex-compatible `POST /v1/chat/completions` (both sync JSON and SSE `stream: true`), deterministic prompt complexity scorer & tier router (cheap/fast vs frontier), upstream provider circuit breakers (Closed/Open/Half-Open) with automatic 429/5xx fallback, and `X-FinOps-*` response headers. | `/v1/chat/completions`, local & GCP `LLMProvider` adapters | `core-contracts`, `budget-and-ratelimit`, `semantic-cache` |
| `sql-cost-guard` | `POST /v1/sql/analyze` and `POST /v1/sql/execute` SQL cost interceptor: `sqlglot` multi-dialect AST analysis (sargable partition filter enforcement, `SELECT *`, `CROSS JOIN`, unbounded subqueries, DML/DDL block), DuckDB catalog/EXPLAIN local byte estimator & BigQuery `dry_run=True` GCP estimator (including 10 MiB minimum billing), and non-mutating safe rewrite suggester. | `/v1/sql/*`, table catalog metadata, local DuckDB & GCP BigQuery adapters | `core-contracts`, `budget-and-ratelimit` |
| `finops-ledger-and-obs` | Non-blocking async event outbox (Redis Streams local ↔ Cloud Pub/Sub GCP), batched idempotent ledger worker, dbt Core marts (`fct_llm_spend`, `fct_warehouse_scans`, `mart_tenant_unit_economics`), OpenTelemetry GenAI (`gen_ai.*`) tracing/metrics, Grafana/Prometheus dashboards, GCP Terraform modules, 500-prompt + 100-SQL golden evals, and 5,000-request replay benchmark. | `raw_llm_events`, `raw_sql_events`, dbt marts, `infra/terraform/gcp/`, `evals/`, `benchmarks/` | `core-contracts`, `llm-gateway`, `sql-cost-guard` |

---

## 2. Dependency Graph & Build Order

```mermaid
flowchart TD
    CC["core-contracts"] --> BR["budget-and-ratelimit"]
    CC --> SC["semantic-cache"]
    BR --> LG["llm-gateway"]
    SC --> LG
    BR --> SG["sql-cost-guard"]
    LG --> LO["finops-ledger-and-obs"]
    SG --> LO
```

**Canonical Build Order (Strictly Bottom-Up):**
1. `core-contracts` *(Foundation — zero I/O, unlocks parallel work)*
2. `budget-and-ratelimit` **∥** `semantic-cache` *(Can be built & tested in parallel once `core-contracts` passes)*
3. `llm-gateway` **∥** `sql-cost-guard` *(Can be built & tested in parallel once Layer 2 passes)*
4. `finops-ledger-and-obs` *(Unifies both streams into dbt marts, OTel/Grafana, Terraform, Evals, Benchmarks, and `make demo`)*

---

## 3. Boundary Invariants

1. **No Cycles:** Arrows point strictly downward in the DAG above. Neither `budget-and-ratelimit` nor `semantic-cache` imports the other; `llm-gateway` orchestrates them cleanly.
2. **Contracts Live at the Provider Boundary:** Every cross-module call goes through a typed `Protocol` defined in `core-contracts` (`src/finops/ports/`) and documented in [docs/API_CONTRACTS.md](../docs/API_CONTRACTS.md).
3. **Independent Verification:** Each module ships with its own unit + contract test suite and passes `make check-fast` + `make test` before the next dependent module starts.
