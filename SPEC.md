# Spec: Aegis — Token & Query FinOps Control Plane — V1

> **Status:** Proposed — Pending Human Review & Approval before Phase 2 / Code Implementation begins.  
> **Capability Map:** [spec/capability-map.md](./spec/capability-map.md)  
> **Companion Docs:** [docs/RESEARCH_AND_LEAK_AUDIT.md](./docs/RESEARCH_AND_LEAK_AUDIT.md) · [docs/SYSTEM_DESIGN.md](./docs/SYSTEM_DESIGN.md) · [docs/API_CONTRACTS.md](./docs/API_CONTRACTS.md) · [CONSTRAINTS.md](./CONSTRAINTS.md)

---

## 1. Objective

### Problem
AI-powered SaaS companies and data-intensive startups routinely waste **30–60% of combined LLM inference and analytical data warehouse spend** due to four preventable operational failures:
1. Sending repetitive or near-identical prompts to expensive frontier models without tenant-safe semantic caching.
2. Routing simple classification, extraction, or summarization tasks to flagship models instead of fast/cheap tier models.
3. Uncapped tenant traffic or concurrent retry bursts burning through monthly LLM budgets before billing alerts fire.
4. Ad-hoc or BI-generated SQL queries triggering full-table scans (`SELECT *`, missing or non-sargable partition filters, accidental `CROSS JOIN`s) on large warehouse tables.

Existing open-source gateways (LiteLLM) lack tenant-isolated semantic caching with entity collision guards and offer zero data warehouse SQL governance; enterprise gateways (Portkey) are proprietary SaaS and also ignore warehouse spend; warehouse tools ignore LLM tokens. **No lightweight, self-hostable control plane unifies LLM token governance and warehouse scan prevention into one tenant unit-economics ledger.**

### Target Users & Buyers
- **Primary Buyer:** VP of Engineering, CTO, Head of AI Infrastructure, or Staff Data Platform Engineer at Series A–C AI startups spending \$15k–\$250k+/month across LLMs and BigQuery/Snowflake/DuckDB.
- **Primary Operators:** Backend/AI Engineers integrating the OpenAI-compatible proxy (`base_url` drop-in swap) and Data/Analytics Engineers enforcing SQL cost gates and reading dbt unit-economics marts.

### V1 Core Capabilities
1. **OpenAI/Vertex-Compatible LLM Gateway (`POST /v1/chat/completions`)** supporting both synchronous JSON and Server-Sent Events (`stream: true`), per-tenant API keys, sliding-window RPM/TPM rate limits, atomic hard monthly USD caps (Reserve-Execute-Reconcile), complexity-based model routing, and circuit-broken fallback providers.
2. **Tenant-Isolated 2-Tier Semantic Cache** (L1 Redis exact hash + L2 Postgres `pgvector` HNSW) using local CPU FastEmbed ONNX (`BAAI/bge-small-en-v1.5`), strictly partitioned by `(tenant_id, system_prompt_hash, model_policy_id, tools_hash, temperature_bucket)`, guarded by deterministic **Entity / Temporal / Numeric / Negation mismatch checks** and Redis single-flight request coalescing.
3. **Warehouse SQL Cost Interceptor (`POST /v1/sql/analyze`, `POST /v1/sql/execute`)** combining `sqlglot` AST static analysis (sargable partition predicate enforcement, `SELECT *`, `CROSS JOIN`, DML/DDL guard) with DuckDB catalog/EXPLAIN local estimation and BigQuery `dry_run=True` GCP estimation (including 10 MiB per-table minimum billing), returning machine-readable violations and safe non-mutating rewrite suggestions.
4. **Unified Async FinOps Ledger & dbt Analytics Marts** streaming idempotent cost events asynchronously via Redis Streams (local) / Cloud Pub/Sub (GCP) into DuckDB (local) / BigQuery (GCP) and modeling `fct_llm_spend`, `fct_warehouse_scans`, and `mart_tenant_unit_economics`.
5. **Cloud Portability & Observability:** Runs 100% locally at \$0 via `docker compose up` + `make demo`, swaps to GCP in <30 minutes via `CLOUD_PROVIDER=gcp` + validated Terraform modules, and emits OpenTelemetry GenAI (`gen_ai.*`) traces/metrics to Grafana.
6. **Reproducible Evals & Benchmarks:** Automated 500-prompt semantic cache drift eval, 100-query SQL guard eval, and 5,000-request replay benchmark integrated into CI.

---

## 2. Tech Stack

- **Runtime:** Python 3.12+, `uv` package manager, FastAPI 0.115+, Uvicorn, Pydantic v2, `pydantic-settings`, `httpx`
- **Hot State & Async Outbox:** Redis 7 (`redis.asyncio` with Lua scripts & Redis Streams) ↔ GCP Cloud Memorystore + Cloud Pub/Sub
- **Control Plane DB & Vector Cache:** PostgreSQL 16 + `pgvector` 0.7+ (HNSW cosine index) ↔ GCP Cloud SQL / AlloyDB
- **Embeddings:** `fastembed` (`BAAI/bge-small-en-v1.5`, 384-d quantized ONNX on CPU) ↔ Optional Vertex AI Embeddings adapter
- **SQL Parsing & Warehouse:** `sqlglot` 25+, DuckDB 1.1+, `dbt-core` 1.8+ + `dbt-duckdb` ↔ BigQuery (`google-cloud-bigquery` `dry_run=True`) + `dbt-bigquery`
- **Observability:** `opentelemetry-sdk`, `opentelemetry-instrumentation-fastapi`, OTLP exporter, Prometheus, Grafana (pre-provisioned dashboards) ↔ GCP Cloud Trace & Cloud Monitoring
- **IaC & CI:** Docker Compose v2, Terraform >= 1.8 (`infra/terraform/gcp/`), `tflint`, GitHub Actions, `ruff`, `mypy --strict`, `pytest`, `pytest-cov`, `import-linter`, `gitleaks`, `semgrep`, `osv-scanner`

---

## 3. Commands

```bash
# Local Development & Demo
make up                  # Start Postgres(pgvector), Redis, OTel Collector, Prometheus, Grafana
make down                # Tear down local containers and volumes
make run                 # Run FastAPI control plane locally with hot reload (CLOUD_PROVIDER=local)
make demo                # 60-second reproducible E2E demo (seed, LLM+SQL traffic, dbt build, metrics summary)

# Testing & Quality Gates
make check-fast          # (<5s) ruff check + ruff format --check + mypy --strict + lint-imports + gitleaks --redact
make test                # (<90s) uv run pytest tests/unit tests/contract --cov=src/finops --cov-fail-under=85
make test-integration    # uv run pytest tests/integration (requires make up)
make dbt-test            # dbt build --project-dir warehouse/dbt --profiles-dir warehouse/dbt --target local
make tf-validate         # terraform fmt -check -recursive infra/terraform && terraform -chdir=infra/terraform/gcp validate
make eval                # uv run python evals/run_cache_eval.py --gate && uv run python evals/run_sql_eval.py --gate
make benchmark           # uv run python benchmarks/run_benchmark.py --requests 5000 --output benchmarks/RESULTS.md
make check-full          # Complete CI pipeline locally
```

---

## 4. Project Structure

```text
finops-control-plane/
├── src/finops/
│   ├── domain/          # Pure Python: models, micro-USD math, pricing catalog, entity/SQL guards (zero I/O)
│   ├── ports/           # typing.Protocol definitions for all infrastructure dependencies
│   ├── adapters/
│   │   ├── local/       # Redis Lua, pgvector HNSW, FastEmbed, DuckDB, Mock/Ollama LLM, Redis Streams
│   │   └── gcp/         # BigQuery dry_run, Vertex AI Gemini, Cloud Pub/Sub, Cloud Secret Manager
│   ├── services/        # GatewayService, BudgetService, SemanticCacheService, SqlGuardService, LedgerWorker
│   ├── api/             # FastAPI routers, auth/correlation middleware, Pydantic I/O schemas, DI container
│   └── telemetry/       # Structured JSON logger, OTel GenAI spans & bounded-cardinality metrics
├── warehouse/dbt/       # models/staging/, models/marts/ (fct_llm_spend, fct_warehouse_scans, mart_tenant_unit_economics)
├── infra/
│   ├── docker/          # docker-compose.yml, init-db.sql, otel-collector.yaml, prometheus.yml, grafana/
│   └── terraform/gcp/   # main.tf, cloud_run.tf, cloud_sql.tf, memorystore.tf, bigquery.tf, pubsub.tf, iam.tf
├── evals/               # datasets/ (500 prompts + 100 SQL queries) & CI gate runners
├── benchmarks/          # 5,000-request replay benchmark + generated RESULTS.md
├── tests/               # unit/, contract/, integration/
├── docs/                # Research, System Design, API Contracts, Observability, Evals, decisions/ADR-*.md
├── spec/                # capability-map.md
└── tasks/               # plan.md, todo.md
```

---

## 5. Code Style

- Python 3.12 with `from __future__ import annotations`, strict `mypy --strict`, `ruff` (line length 100, rules `E,F,I,UP,B,ASYNC,S,SIM,RUF`).
- Frozen dataclasses (`@dataclass(frozen=True, slots=True)`) in `domain/`; Pydantic v2 models (`model_config = ConfigDict(extra="forbid")`) strictly at API & external adapter boundaries.
- Money is ALWAYS represented as `int` micro-USD (`1 USD = 1_000_000`) internally and serialized as 6-decimal strings or `Decimal` externally — NEVER `float`.
- Canonical example lives in [AGENTS.md](./AGENTS.md#canonical-code-style-example).

---

## 6. Testing Strategy

| Level | Location | Scope & Rules |
|---|---|---|
| **Unit** | `tests/unit/` | Pure domain logic: pricing calculation (cached/reasoning tokens), entity/temporal/numeric/negation cache guard, complexity scorer, `sqlglot` AST sargability analyzer, circuit breaker state machine. Zero network/DB. |
| **Contract** | `tests/contract/` | FastAPI HTTP/SSE contract tests (status codes, `APIError` envelope, `X-FinOps-*` headers, `Idempotency-Key` conflict/replay, OpenAI schema compatibility) + Hexagonal adapter conformance tests ensuring Local and GCP adapters satisfy identical `Protocol` contracts (with stubbed GCP SDK transport). |
| **Integration** | `tests/integration/` | Real Dockerized Redis 7, Postgres 16 + `pgvector`, and DuckDB: concurrent 50-goroutine/task budget race test (zero overrun), single-flight stampede test (50 concurrent identical prompts → exactly 1 upstream LLM call), tenant isolation canary test, Redis Stream → DuckDB batched idempotent ledger test. |
| **Data (dbt)** | `warehouse/dbt/tests/` | `not_null`, `unique`, `accepted_values`, and singular reconciliation test proving `SUM(fct_llm_spend.cost_usd) == SUM(raw_llm_events.cost_usd)` within `1e-6`. |
| **Golden Evals** | `evals/` | 500-prompt semantic cache drift suite + 100-query SQL cost guard adversarial suite run in CI. |

---

## 7. Boundaries

- **Always:** Enforce `CONSTRAINTS.md`, preserve Hexagonal boundaries, bind `tenant_id` on every cache/budget query, redact secrets/prompts from logs, run `make check-fast` after edits and `make test` at task completion.
- **Ask First:** Adding Python dependencies, changing public API/DB schemas after Phase 1, modifying `CONSTRAINTS.md` or Terraform IAM, or changing default similarity thresholds.
- **Never:** Commit secrets, use `float` for money, write synchronously to DuckDB/BigQuery on the gateway hot path, bypass tenant scoping in semantic cache, import cloud SDKs in `domain/`/`services/`, or weaken tests/linters to turn CI green.

---

## 8. Success Criteria (V1 Done Definition)

All criteria below must be mechanically verified before V1 is marked shipped:
1. **End-to-End Local Demo (`make demo`):** Spins up cleanly from scratch on any machine with Docker in ≤60 seconds at \$0 cost, executes mixed LLM (sync + streaming) and SQL traffic across ≥2 tenants, builds dbt marts, and prints verified unit-economics metrics.
2. **Gateway Latency SLO:** Measured p95 control-plane overhead is **≤35ms** (cache hit and cache miss proxy overhead excluding upstream LLM time) on the 5,000-request benchmark.
3. **Zero Budget Overrun Under Concurrency:** 50 concurrent requests against a tenant with \$0.05 remaining budget NEVER exceed \$0.05 total settled spend (verified in integration test).
4. **Zero Stampede Duplication:** 50 concurrent identical uncached prompts trigger **exactly 1** upstream LLM call via Redis single-flight coalescing.
5. **Zero Cross-Tenant Leakage:** 100% pass (0 leaks) on cross-tenant semantic cache canary tests across identical prompts from different tenants.
6. **Proven Semantic Cache Quality:** On the 500-prompt golden eval set, the chosen similarity threshold + entity/temporal/numeric/negation guard achieves **≤1.5% false-positive drift** and **≥30% hit rate** on paraphrase prompts, outperforming raw cosine similarity in an automated threshold comparison table (`0.88` vs `0.93` vs `0.96`).
7. **Proven SQL Cost Guard:** On the 100-query adversarial SQL eval suite, catches **100%** of forbidden patterns (unbounded scans, function-wrapped partition columns, `OR`-defeated pruning, `SELECT *` on wide fact tables, `CROSS JOIN`, DML/DDL) with **≤2% false positives** on valid pruned queries, and accurately applies BigQuery's 10 MiB minimum table billing rule in cost estimation.
8. **Ledger & Unit-Economics Accuracy:** Async outbox worker writes 100% of events with zero duplicates under simulated crash/replay; `dbt build` passes all schema + reconciliation tests.
9. **GCP Portability Verified:** `CLOUD_PROVIDER=gcp` adapter unit/contract tests pass, and `terraform fmt -check`, `terraform validate`, and `tflint` pass in GitHub Actions with zero errors.
10. **Sellable Remote-Trust Artifacts:** `README.md`, `SYSTEM_DESIGN.md`, 4 ADRs, `OBSERVABILITY_AND_RUNBOOKS.md`, `benchmarks/RESULTS.md`, green GitHub Actions CI, and Grafana dashboard JSON all committed.

---

## 9. Out of Scope (Deferred to V2 Backlog)

Explicitly excluded from V1 to protect scope and quality:
- **Full Next.js/React Multi-User RBAC Web Console with SSO/SAML:** V1 ships a Grafana executive FinOps dashboard + a lightweight read/policy Admin UI (or FastAPI-served static UI adhering to `DESIGN.md`), deferring full SSO/SAML RBAC org management to V2.
- **Snowflake & Databricks SQL Cost Adapters:** V1 ships DuckDB (local) + BigQuery `dry_run` (GCP) via the `WarehouseClient` port; Snowflake `EXPLAIN`/credit estimation and Databricks SQL Warehouse adapters defer to V2.
- **Automatic Silent SQL Query Rewriting in Execution Path:** V1 blocks non-compliant queries and returns an explicit suggested rewrite diff; opt-in automatic rewriting defers to V2 after customer validation.
- **Fine-Tuned ML Complexity Classifier:** V1 uses a transparent, deterministic heuristic/weighted complexity scorer (<1ms, zero GPU); an optional distilled classifier defers to V2.
- **Multi-Region Active-Active Replication:** V1 targets single-region Cloud Run + Memorystore + Cloud SQL; multi-region active-active defers to V2.
- **Stripe Automated Customer Billing/Invoicing Integration:** V1 produces chargeback/showback `mart_tenant_unit_economics` tables and API exports; automated Stripe metered billing webhooks defer to V2.

---

## 10. Open Questions (Resolve Before Phase 1 Code)

1. **Admin Dashboard Surface for V1:** Should V1 include **only pre-provisioned Grafana dashboards + REST Admin API**, OR also a **lightweight minimal Admin/Playground web UI** styled strictly with `DESIGN.md` (Linear dark theme) for live demos? *(Recommended: Pre-provisioned Grafana for telemetry/FinOps charts + a crisp single-page Playground/Policy Console served cleanly via FastAPI/React or Vite for instant buyer/recruiter demos.)*
2. **Local LLM Upstream Default:** Should `make demo` default to a **deterministic zero-dependency Mock LLM provider** (fast, 100% reproducible CI, works without downloading 4 GB Ollama weights) with an **optional `LLM_BACKEND=ollama`** profile for local real-model testing? *(Recommended: Yes — deterministic mock by default for 60s `make demo` & CI, Ollama as opt-in profile.)*
3. **Default Degraded Mode When Redis Is Unavailable:** Should a Redis outage default to **`fail_closed` (HTTP 503)** for tenants with hard spend caps (safest for FinOps money protection) and **`fail_open`** for semantic cache lookups? *(Recommended: Yes — cache always fails open to upstream; hard-cap budget enforcement fails closed unless tenant explicitly configures `degraded_budget_mode=local_fallback`.)*
