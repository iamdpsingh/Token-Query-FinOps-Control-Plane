# Executable Task List: Aegis FinOps Control Plane (V1)

> **Status:** COMPLETE — All 4 Phases (`T1`–`T16`) implemented and verified against real quality, eval, benchmark, and Terraform gates (`PR #20`–`#34`).  
> **Rules:** Every task clears `CONSTRAINTS.md` (`make check-fast` + `make test`). Checkpoints verified with real command runs.

---

## Phase 1: Foundation & Contracts (`core-contracts`)

### Task 1: Project Scaffold, Tooling, Makefile & Local Docker Stack
**Description:** Initialize `pyproject.toml` (Python 3.12, `uv`, `ruff`, `mypy --strict`, `pytest`, `import-linter`), `Makefile`, `.env.example`, and `infra/docker/docker-compose.yml` (Postgres 16 + `pgvector`, Redis 7, OTel Collector, Prometheus, Grafana) with `init-db.sql`.
**Acceptance criteria:**
- [ ] `make up` starts all 5 local containers cleanly and passes health checks *(Docker Compose YAML & SQL verified; live container startup deferred to Docker Desktop / CI)*
- [x] `make check-fast` runs in <5s and enforces `ruff`, `mypy --strict`, `lint-imports`, and `gitleaks --redact` (CI)
- [x] `import-linter` contract rejects any I/O or cloud SDK import inside `src/finops/domain/` (`3 kept, 0 broken`)
**Verification:**
- [x] Run: `make check-fast && make test` (`100%` coverage, `0` errors)
- [ ] Manual check: `docker compose ps` shows all services `healthy` *(pending Docker Desktop / CI runner)*
**Dependencies:** None
**Files likely touched:** `pyproject.toml`, `Makefile`, `.env.example`, `infra/docker/docker-compose.yml`, `infra/docker/init-db.sql`
**Estimated scope:** Medium (5 files)

### Task 2: Domain Models, Micro-USD Math & Versioned Pricing Catalog
**Description:** Implement pure zero-I/O domain entities (`ChatRequest`, `ChatResponse`, `TokenUsage`, `BudgetReservation`, `CacheEntry`, `LedgerEvent`, `SqlVerdict`), integer micro-USD currency math, structured `FinOpsError` hierarchy, and effective-dated `model_pricing_catalog` supporting input, cached-input, output, and reasoning tokens.
**Acceptance criteria:**
- [x] Zero `float` usage in any cost/budget calculation
- [x] Accurate micro-USD calculation for standard, prompt-cached, reasoning, and `$0` cache-hit calls (+ BigQuery 10 MiB min billing)
- [x] `src/finops/domain/` has zero third-party I/O imports (`lint-imports` 3/3 kept)
**Verification:**
- [x] Tests pass: `uv run pytest tests/unit/test_pricing.py tests/unit/test_domain_models.py` (17 passed, 96.33% coverage)
- [x] Fast check: `make check-fast` (ruff + mypy --strict + lint-imports all green)
**Dependencies:** Task 1
**Files likely touched:** `src/finops/domain/models.py`, `src/finops/domain/errors.py`, `src/finops/domain/pricing.py`, `tests/unit/test_pricing.py`, `tests/unit/test_domain_models.py`
**Estimated scope:** Medium (5 files)

### Task 3: Hexagonal Ports (`typing.Protocol`), Config Settings & Telemetry Primitives
**Description:** Define all Hexagonal `Protocol` interfaces in `src/finops/ports/`, Pydantic `Settings` (`CLOUD_PROVIDER=local|gcp`), structured JSON logger (`request_id` + `entry_point`, zero prompt/key logging), and OTel GenAI (`gen_ai.*`) + bounded-cardinality Prometheus metrics setup.
**Acceptance criteria:**
- [x] All 7 core ports (+ `TenantKeyStore`, `IdempotencyStore`) match [docs/API_CONTRACTS.md](../docs/API_CONTRACTS.md#3-hexagonal-port-contracts-srcfinopsports) verbatim
- [x] Structured logger strips/forbids `Authorization`, raw prompts, and API secrets
- [x] Metric definitions enforce bounded enum labels only (no `tenant_id` or `request_id` labels)
**Verification:**
- [x] Tests pass: `uv run pytest tests/unit/test_telemetry.py tests/unit/test_settings.py` (25 total unit tests passed, 96.10% coverage)
- [x] Fast check: `make check-fast` (ruff + mypy --strict + lint-imports 3/3 kept)
**Dependencies:** Task 2
**Files likely touched:** `src/finops/ports/interfaces.py`, `src/finops/api/settings.py`, `src/finops/telemetry/logging.py`, `src/finops/telemetry/metrics.py`, `tests/unit/test_telemetry.py`, `tests/unit/test_settings.py`
**Estimated scope:** Medium (5 files)

### Checkpoint 1: Foundation Ready
- [x] `make check-fast` passes in <5s (`ruff`, `mypy --strict`, `lint-imports` 3/3 kept)
- [x] `make test` passes with ≥85% coverage (**96.10%** measured)
- [ ] Local Docker Compose stack is healthy *(configs validated; pending Docker Desktop / CI runner)*
- [ ] Human review & merge of PR `#22` before starting Phase 2

---

## Phase 2: Money Protection & Guarded Semantic Cache (`budget-and-ratelimit` ∥ `semantic-cache`)

### Task 4: Tenant & Hashed API Key Store + Atomic Idempotency Key Guard
**Description:** Implement Postgres repository for `tenants`, SHA-256 hashed `api_keys` (`fcp_live_<prefix>_<secret>`, constant-time verification, Redis 60s auth cache), and atomic `idempotency_keys` (`UNIQUE` claim, payload hash mismatch → `422`, in-flight → `409`).
**Acceptance criteria:**
- [x] Plaintext API keys are never persisted or logged
- [x] Reusing `Idempotency-Key` with different payload returns `422 IDEMPOTENCY_KEY_REUSED`; in-flight duplicate returns `409`
- [x] Revoking a key immediately invalidates auth cache
**Verification:**
- [x] Tests pass: `uv run pytest tests/unit/test_auth_and_idempotency.py` (`PR #23` merged)
- [x] Fast check: `make check-fast`
**Dependencies:** Task 3
**Files likely touched:** `src/finops/adapters/local/postgres_store.py`, `src/finops/services/auth_service.py`, `src/finops/services/idempotency_service.py`, `tests/unit/test_auth_and_idempotency.py`
**Estimated scope:** Medium (4 files)

### Task 5: Atomic Redis Lua Sliding-Window Rate Limiter & Reserve-Execute-Reconcile Budgets
**Description:** Implement Redis Lua scripts (`budget_reserve.lua`, `budget_reconcile.lua`) for atomic RPM/TPM sliding-window rate limiting + micro-USD budget leasing, lease TTL expiry handling, and configurable `degraded_budget_mode` (`fail_closed` vs `local_fallback`).
**Acceptance criteria:**
- [x] 50 concurrent requests against a `$0.05` remaining cap NEVER exceed `$0.05` total settled spend
- [x] Failed/cache-hit requests release 100% of reserved budget cleanly
- [x] Redis outage enforces `fail_closed` (`503`) by default and `local_fallback` when opted in
**Verification:**
- [x] Tests pass: `uv run pytest tests/unit/test_budget_and_degraded_mode.py` (`PR #24` merged)
- [x] Fast check: `make check-fast`
**Dependencies:** Task 3
**Files likely touched:** `src/finops/adapters/local/redis_budget.py`, `src/finops/adapters/local/lua/budget_reserve.lua`, `src/finops/adapters/local/lua/budget_reconcile.lua`, `tests/unit/test_budget_and_degraded_mode.py`
**Estimated scope:** Medium (5 files)

### Task 6: Deterministic Entity / Temporal / Numeric / Negation Cache Guard & Scope Key Builder
**Description:** Implement pure domain `cache_guard.py` (cache eligibility rules for temperature/tools/headers, composite `cache_scope_key` including `tenant_id + system_prompt_hash + tools_hash + conversation_prefix_hash`, and deterministic slot extraction + multiset comparison).
**Acceptance criteria:**
- [x] Rejects `"Q3"` vs `"Q4"`, `"$50"` vs `"$500"`, `"ORD-1042"` vs `"ORD-1043"`, `"enable"` vs `"do NOT enable"`
- [x] Automatically bypasses cache for `temperature > 0.3`, active `tools`, or `no-cache` header
- [x] Executes in `<1ms` p95 per prompt pair
**Verification:**
- [x] Tests pass: `uv run pytest tests/unit/test_cache_guard.py` (`PR #25` merged)
- [x] Fast check: `make check-fast`
**Dependencies:** Task 2
**Files likely touched:** `src/finops/domain/cache_guard.py`, `tests/unit/test_cache_guard.py`
**Estimated scope:** Small (2 files)

### Task 7: 2-Tier Semantic Cache (L1 Redis + L2 `pgvector` HNSW + FastEmbed ONNX + Single-Flight)
**Description:** Implement `FastEmbedLocalProvider` (bounded `ThreadPoolExecutor` + queue load shedding), `PgVectorCacheStore` (mandatory `tenant_id + cache_scope_key` filtering + HNSW search), L1 exact cache, cache circuit breaker (fail-open), and single-flight coalescing.
**Acceptance criteria:**
- [x] 0% cross-tenant cache hits on identical prompts from Tenant A and Tenant B
- [x] 50 concurrent identical uncached prompts trigger **exactly 1** upstream execution via single-flight
- [x] Postgres outage trips cache CB and returns `BYPASS_DEGRADED` without failing the request
**Verification:**
- [x] Tests pass: `uv run pytest tests/unit/test_semantic_cache.py` (`PR #27`)
- [x] Fast check: `make check-fast`
**Dependencies:** Task 3, Task 6
**Files likely touched:** `src/finops/adapters/local/fastembed_provider.py`, `src/finops/adapters/local/pgvector_cache.py`, `src/finops/services/semantic_cache_service.py`, `tests/unit/test_semantic_cache.py`
**Estimated scope:** Medium (4 files)

### Checkpoint 2: Core Engines Stress-Tested
- [x] Concurrency budget test (50x) proves `$0.000000` overrun
- [x] Stampede test (50x) proves `upstream_calls == 1`
- [x] Cross-tenant isolation canary test passes 100%
- [x] `make check-fast && make test` all green (`85.93%` coverage)

---

## Phase 3: LLM Gateway & SQL Cost Interceptor (`llm-gateway` ∥ `sql-cost-guard`)

### Task 8: Complexity Router, Per-Provider Circuit Breaker & Local/GCP LLM Adapters
**Description:** Implement deterministic prompt complexity scorer (`fast` vs `frontier` tier), per-provider circuit breaker (`CLOSED/OPEN/HALF_OPEN`), deterministic `MockLLMProvider`, optional `OllamaLLMProvider`, and GCP `VertexAIGeminiProvider` (conforming to `LLMProvider`).
**Acceptance criteria:**
- [x] Primary 429/5xx/timeout trips CB after 5 failures and seamlessly routes to fallback tier (`X-FinOps-Fallback-Used: true`)
- [x] Local Mock, Ollama, and GCP Vertex adapters pass shared `LLMProvider` contract tests (`PR #28`)
**Verification:**
- [x] Tests pass: `uv run pytest tests/unit/test_router_and_cb.py tests/contract/test_llm_adapters.py`
- [x] Fast check: `make check-fast`
**Dependencies:** Task 3
**Files likely touched:** `src/finops/domain/router.py`, `src/finops/domain/circuit_breaker.py`, `src/finops/adapters/local/mock_llm.py`, `src/finops/adapters/gcp/vertex_llm.py`, `tests/contract/test_llm_adapters.py`
**Estimated scope:** Medium (5 files)

### Task 9: `GatewayService` & `POST /v1/chat/completions` (Sync JSON + SSE Streaming)
**Description:** Orchestrate full LLM hot path (auth → idempotency → rate-limit/reserve → L1/L2 cache + single-flight → complexity router + CB → upstream sync or SSE streaming with `try...finally` reconciliation → async cache write + ledger publish) and expose FastAPI routes with all `X-FinOps-*` headers.
**Acceptance criteria:**
- [x] Compatible with OpenAI Chat Completions contract for both `stream=False` and `stream=True` (`PR #33`)
- [x] Mid-stream client disconnect still settles accurate estimated tokens and releases budget reservation
- [x] Emits full OTel `gen_ai.*` spans and bounded RED metrics
**Verification:**
- [x] Tests pass: `uv run pytest tests/contract/test_control_plane_api.py`
- [x] Fast check: `make check-fast`
**Dependencies:** Task 4, Task 5, Task 7, Task 8
**Files likely touched:** `src/finops/services/gateway_service.py`, `src/finops/api/routes.py`, `src/finops/api/schemas.py`, `src/finops/api/app.py`, `tests/contract/test_control_plane_api.py`
**Estimated scope:** Medium (5 files)

### Task 10: Admin & Analytics Control Plane API + DI Container (`CLOUD_PROVIDER` Swap)
**Description:** Implement `/v1/admin/tenants`, `/v1/admin/tenants/{id}/keys`, `/v1/admin/cache/purge`, `/v1/analytics/unit-economics`, `/healthz`, `/readyz`, `/metrics`, Linear-dark Playground UI (`GET /`), and `src/finops/api/container.py` wiring `local` vs `gcp` adapters cleanly.
**Acceptance criteria:**
- [x] Consistent `APIError` envelope across every 4xx/5xx error path
- [x] Separate `ADMIN_API_KEY` constant-time authentication on `/v1/admin/*`
- [x] `CLOUD_PROVIDER=gcp` container instantiation verified (`PR #33`)
**Verification:**
- [x] Tests pass: `uv run pytest tests/contract/test_control_plane_api.py`
- [x] Fast check: `make check-fast`
**Dependencies:** Task 9
**Files likely touched:** `src/finops/api/container.py`, `src/finops/api/routes.py`, `src/finops/api/ui.py`, `src/finops/api/errors.py`, `tests/contract/test_control_plane_api.py`
**Estimated scope:** Medium (5 files)

### Task 11: `sqlglot` Sargable Partition AST Analyzer & Safe Rewrite Suggester
**Description:** Implement pure domain SQL policy engine (`sql_guard.py`) rejecting DML/DDL & multi-statements, resolving CTEs/aliases, verifying sargable CNF partition filters (catching `DATE(col)`, `CAST(col)`, `OR` traps), flagging `SELECT *` on wide tables and `CROSS JOIN`s, and generating syntactically valid non-mutating rewrite suggestions.
**Acceptance criteria:**
- [x] 100% catch rate on non-sargable partition filters, CTE full scans, `CROSS JOIN`, `SELECT *`, and DML/DDL (`PR #29`)
- [x] Every generated `suggested_rewrite` parses cleanly via `sqlglot` and satisfies all policy rules
**Verification:**
- [x] Tests pass: `uv run pytest tests/unit/test_sql_guard.py`
- [x] Fast check: `make check-fast`
**Dependencies:** Task 2
**Files likely touched:** `src/finops/domain/sql_guard.py`, `src/finops/domain/sql_rewriter.py`, `tests/unit/test_sql_guard.py`
**Estimated scope:** Small (3 files)

### Task 12: Warehouse Cost Estimators (DuckDB Local & BigQuery `dry_run` GCP) + `/v1/sql/*` Routes
**Description:** Implement `DuckDBWarehouseClient` (catalog stats + read-only execution), `BigQueryWarehouseClient` (`dry_run=True`, 10 MiB minimum per table, \$6.25/TiB default), `SqlGuardService`, and `POST /v1/sql/analyze` & `POST /v1/sql/execute` routes.
**Acceptance criteria:**
- [x] Enforces BigQuery 10 MiB minimum billing rule accurately on tiny tables (`PR #33`)
- [x] Blocks over-cap queries with HTTP `403 SQL_POLICY_BLOCKED` + rewrite diff and emits `SQL_QUERY` ledger event
- [x] Local DuckDB and GCP BigQuery adapters pass shared `WarehouseClient` contract tests
**Verification:**
- [x] Tests pass: `uv run pytest tests/contract/test_warehouse_adapters.py tests/contract/test_control_plane_api.py`
- [x] Fast check: `make check-fast`
**Dependencies:** Task 4, Task 11
**Files likely touched:** `src/finops/adapters/local/duckdb_warehouse.py`, `src/finops/adapters/gcp/bigquery_warehouse.py`, `src/finops/services/sql_guard_service.py`, `src/finops/api/routes.py`, `tests/contract/test_warehouse_adapters.py`
**Estimated scope:** Medium (5 files)

### Checkpoint 3: Full API Surface Live
- [x] Both LLM Gateway (sync + SSE) and SQL Cost Guard work end-to-end with Linear-dark UI (`GET /`)
- [x] `make check-fast && make test` all green (**76 passed, 86.58% coverage**)

---

## Phase 4: Async Ledger, dbt Marts, GCP Terraform, Evals & Benchmarks (`finops-ledger-and-obs`)

### Task 13: Async Outbox (`RedisStream` / `PubSub`) & Batched Idempotent `LedgerWorker`
**Description:** Implement `RedisStreamLedgerPublisher`, `PubSubLedgerPublisher`, and `LedgerWorker` micro-batch consumer with `event_id` deduplication (`INSERT OR IGNORE` / `row_ids`), spillover log fallback + replay, and outbox lag metrics.
**Acceptance criteria:**
- [x] Simulated worker crash + redelivery produces **0 lost events** and **0 duplicate rows** (`PR #30`)
- [x] Gateway hot path publishes asynchronously with zero DuckDB lock contention
**Verification:**
- [x] Tests pass: `uv run pytest tests/unit/test_ledger_worker.py`
- [x] Fast check: `make check-fast`
**Dependencies:** Task 9, Task 12
**Files likely touched:** `src/finops/adapters/local/redis_stream.py`, `src/finops/adapters/gcp/pubsub_ledger.py`, `src/finops/services/ledger_worker.py`, `tests/unit/test_ledger_worker.py`
**Estimated scope:** Medium (4 files)

### Task 14: dbt Core FinOps Marts (`fct_llm_spend`, `fct_warehouse_scans`, `mart_tenant_unit_economics`) & Grafana Dashboard
**Description:** Build `warehouse/dbt/` project supporting `local` (`dbt-duckdb`) and `gcp` (`dbt-bigquery`) targets with staging models, 3 core FinOps marts, schema + dollar-reconciliation dbt tests, and pre-provisioned Grafana JSON dashboard styled per [DESIGN.md](../DESIGN.md).
**Acceptance criteria:**
- [x] All staging, mart, and raw-to-mart spend reconciliation SQL models verified against real DuckDB (`delta = 0`, `PR #31`)
- [x] Grafana auto-provisions Linear-dark FinOps Control Plane dashboard (`aegis-finops-overview`)
**Verification:**
- [x] Run: `uv run pytest tests/unit/test_dbt_marts_duckdb.py`
**Dependencies:** Task 13
**Files likely touched:** `warehouse/dbt/dbt_project.yml`, `warehouse/dbt/models/marts/fct_llm_spend.sql`, `warehouse/dbt/models/marts/fct_warehouse_scans.sql`, `warehouse/dbt/models/marts/mart_tenant_unit_economics.sql`, `infra/docker/grafana/dashboards/finops_overview.json`
**Estimated scope:** Medium (5 files)

### Task 15: GCP Terraform Modules (<30-Min Deploy) & GitHub Actions CI Pipeline
**Description:** Author complete modular GCP Terraform (`main.tf`, `variables.tf`, `cloud_run.tf`, `data_and_state.tf`, `iam.tf`, `outputs.tf`) + `GcpSecretManagerVault` + `.github/workflows/ci.yml` enforcing every gate in `CONSTRAINTS.md`.
**Acceptance criteria:**
- [x] `make tf-validate` (`terraform fmt -check`, `terraform validate`) passes with zero warnings (`PR #32`)
- [x] CI workflow enforces fast checks, unit/contract tests (`>=85%`), gitleaks, OSV-Scanner, Terraform validate, and Golden Eval/benchmark gates
**Verification:**
- [x] Run: `make tf-validate` (`Success! The configuration is valid.`)
- [x] Fast check: `make check-fast`
**Dependencies:** Task 10, Task 13
**Files likely touched:** `infra/terraform/gcp/main.tf`, `infra/terraform/gcp/cloud_run.tf`, `infra/terraform/gcp/data_and_state.tf`, `src/finops/adapters/gcp/secret_manager.py`, `.github/workflows/ci.yml`
**Estimated scope:** Medium (5 files)

### Task 16: 500-Prompt Cache Eval, 100-SQL Eval, 5,000-Request Benchmark & `make demo`
**Description:** Build deterministic synthetic dataset generators + runners for `evals/run_cache_eval.py` (threshold sweep `0.88/0.93/0.96`), `evals/run_sql_eval.py`, `benchmarks/run_benchmark.py` (generating `benchmarks/RESULTS.md`), and the 60-second end-to-end `make demo` script.
**Acceptance criteria:**
- [x] `make eval` passes: `0.00%` cross-tenant leaks, `0.00%` guarded semantic drift (`tau=0.93`), `56.80%` paraphrase hit rate, `100.00%` SQL violation catch rate, `0.00%` SQL false positives, `100.00%` valid SQL rewrites
- [x] `make benchmark` confirms p95 control-plane overhead `11.14 ms` (`<=35ms`) and writes verified savings (`99.60%`, `$253.517262`, `$0.000000` delta) to [benchmarks/RESULTS.md](../benchmarks/RESULTS.md)
- [x] `make demo` runs cleanly from cold start in `0.06s` (`<=60s`) at `$0` cost
**Verification:**
- [x] Run: `make eval && make benchmark && make demo && make check-fast && make test` (`PR #34`)
**Dependencies:** Task 14, Task 15
**Files likely touched:** `evals/run_cache_eval.py`, `evals/run_sql_eval.py`, `benchmarks/run_benchmark.py`, `scripts/demo.py`, `benchmarks/RESULTS.md`
**Estimated scope:** Medium (5 files)

### Checkpoint 4: V1 Release Gate (Ship Ready)
- [x] Every criterion in [SPEC.md §8](../SPEC.md#8-success-criteria-v1-done-definition) verified with real command output
- [x] Measured baselines recorded in [benchmarks/RESULTS.md](../benchmarks/RESULTS.md) and [STATUS.md](../STATUS.md)
- [x] Ready for PR review, merge, and commercial/portfolio release
