# AGENTS.md — Engineering Operating Contract for `finops-control-plane`

> **Mandatory Rule:** Read `CONSTRAINTS.md` before writing any code. Do not weaken `CONSTRAINTS.md`, silence linters, or skip/delete tests to make a change pass.

This file is the persistent Level-1 context for every AI coding agent and human engineer working on **Aegis FinOps Control Plane** (Project 1: Token & Query FinOps Control Plane). `CLAUDE.md` mirrors this file by reference; keep all canonical rules here.

---

## 1. Product Identity & Engineering Bar

We are building a **commercially sellable, self-hostable B2B AI + Data Warehouse FinOps Control Plane** that:
1. Intercepts LLM traffic via an OpenAI/Vertex-compatible gateway (`/v1/chat/completions`, sync + SSE streaming) with tenant-isolated semantic caching, complexity-based routing, circuit-broken fallbacks, sliding-window rate limits, and atomic hard spend caps.
2. Intercepts analytical SQL queries (`/v1/sql/analyze`, `/v1/sql/execute`) via `sqlglot` AST sargability/anti-pattern checks and DuckDB/BigQuery `dry_run` byte-cost estimation with safe rewrite suggestions.
3. Unifies both spend streams into an idempotent, async FinOps ledger and dbt analytics mart (`fct_llm_spend`, `fct_warehouse_scans`, `mart_tenant_unit_economics`) instrumented with OpenTelemetry GenAI (`gen_ai.*`) conventions.
4. Runs **100% locally at \$0 cost** (`docker compose up` / `make demo`) and swaps cleanly to **GCP in <30 minutes** via `CLOUD_PROVIDER=gcp` and validated Terraform modules.

**Zero-Error Standard:** Treat every module as production software handling customer money and tenant data. Never sacrifice tenant isolation, budget atomicity, or hot-path latency for convenience.

---

## 2. Tech Stack (Pinned Baseline)

| Layer | Local (\$0) | GCP (<30-min Swap) | Language / Runtime |
|---|---|---|---|
| Control Plane API | FastAPI + Uvicorn (Python 3.12) | Cloud Run | Python 3.12 (`uv` / `pyproject.toml`) |
| Validation & Config | Pydantic v2 + `pydantic-settings` | Same | Strict typing (`mypy --strict`) |
| Hot State & Locks | Redis 7 (Lua scripts, Streams) | Cloud Memorystore (Redis) | `redis.asyncio` |
| Semantic Vector Cache & Metadata | PostgreSQL 16 + `pgvector` (HNSW) | Cloud SQL / AlloyDB (`pgvector`) | `psycopg` v3 async pool |
| Local Embeddings | FastEmbed ONNX (`BAAI/bge-small-en-v1.5`, 384-d) | FastEmbed or Vertex AI Embeddings | Local CPU ONNX (~8ms) |
| SQL Cost Guard | `sqlglot` + DuckDB catalog/EXPLAIN | `sqlglot` + BigQuery `dry_run=True` | `sqlglot` >= 25.x |
| Analytics Warehouse & Marts | DuckDB + `dbt-duckdb` | BigQuery + `dbt-bigquery` | dbt Core 1.8+ |
| LLM Upstream | Deterministic Mock / Ollama / Free-Tier API | Vertex AI Gemini endpoints | `httpx.AsyncClient` |
| Observability | OpenTelemetry SDK + OTLP + Grafana/Prometheus | Cloud Trace + Cloud Monitoring | `gen_ai.*` semconv |
| IaC | Docker Compose v2 | Terraform >= 1.8 (`infra/terraform/gcp/`) | `terraform validate` + `tflint` |

---

## 3. Canonical Commands

All checks must be reproducible without an agent via `Makefile`:

```bash
# Environment & Local Stack
make up                 # Start local Postgres(pgvector), Redis, OTel Collector, Prometheus, Grafana
make down               # Stop and clean local containers
make demo               # End-to-end 60-second local demo (seed tenant, run LLM + SQL traffic, dbt build, print summary)

# Quality Gates (must stay green; see CONSTRAINTS.md for budgets)
make check-fast         # (<5s) ruff check + mypy --strict + gitleaks dir . --redact --no-banner
make test               # (<90s) pytest -q --cov=src --cov-report=term-missing
make test-integration   # Integration tests against Dockerized Redis + Postgres(pgvector) + DuckDB
make dbt-test           # dbt build --project-dir warehouse/dbt --profiles-dir warehouse/dbt
make tf-validate        # terraform fmt -check -recursive infra/terraform && terraform validate
make eval               # Run 500-prompt semantic cache drift eval + 100-query SQL guard eval
make benchmark          # Run 5,000-request replay benchmark and regenerate benchmark report
make check-full         # Full CI gate: check-fast + test + dbt-test + tf-validate + eval + security scans
```

---

## 4. Core Engineering Principles (Karpathy + Agent Skills)

1. **Think Before Coding:** Surface assumptions explicitly before editing. If a spec section conflicts with code or is underspecified, **STOP** and ask. Never guess on security, pricing, or budget semantics.
2. **Simplicity First:** Minimum code that satisfies the contract. No speculative abstractions, no unused config flags, no framework magic. Every Hexagonal adapter interface exists strictly to support the Local ↔ GCP swap.
3. **Surgical Changes:** Touch only files belonging to the active task in `tasks/todo.md`. Do not reformat or "clean up" unrelated modules.
4. **Goal-Driven & TDD:** Write the failing test first (RED), implement the minimal fix (GREEN), verify telemetry and constraints, then refactor.
5. **Doubt Non-Trivial Decisions:** For any change touching concurrency (Redis Lua, single-flight coalescing), tenant isolation, streaming token accounting, or SQL AST pruning, run a fresh-context adversarial check before merging.

---

## 5. Architecture & Code Conventions

### Repository Layout
```text
finops-control-plane/
├── AGENTS.md                       # This file (canonical agent rules)
├── CLAUDE.md                       # Pointer for Claude Code harness
├── PROJECT_CONTEXT.md              # Compact multi-agent onboarding & file pointer pack
├── STATUS.md                       # Live phase tracker, blockers & session handoff log
├── CONSTRAINTS.md                  # Mechanically enforced quality bar
├── DESIGN.md                       # Visual design tokens (Linear-inspired FinOps UI)
├── SPEC.md                         # Master V1 specification
├── DECISIONS.md                    # Approved vs Proposed decisions, assumptions & open questions
├── FLOW.md                         # End-to-end user, data, failure & PR workflow diagrams
├── spec/
│   └── capability-map.md           # Non-cyclic module DAG and build order
├── docs/
│   ├── RESEARCH_AND_LEAK_AUDIT.md  # Market positioning + 12-leak production gap audit
│   ├── SYSTEM_DESIGN.md            # Capacity math, latency budgets, CAP, failure modes
│   ├── API_CONTRACTS.md            # REST/SSE contracts, Python Protocols, DB/dbt schemas
│   ├── OBSERVABILITY_AND_RUNBOOKS.md # OTel gen_ai.*, RED/USE metrics, alerts, runbooks
│   ├── EVALS_AND_BENCHMARKS.md     # 500-prompt drift eval, 100-SQL eval, 5k benchmark
│   └── decisions/                  # Architecture Decision Records (ADR-001..004)
├── tasks/
│   ├── plan.md                     # Phased vertical-slice implementation plan
│   └── todo.md                     # Executable checklist with checkpoints
├── src/finops/                     # Application source (Hexagonal Architecture)
│   ├── domain/                     # Pure domain models, errors, pricing, guards (zero I/O)
│   ├── ports/                      # typing.Protocol interfaces (no SDK imports)
│   ├── adapters/
│   │   ├── local/                  # Redis, pgvector, DuckDB, FastEmbed, Mock/Ollama
│   │   └── gcp/                    # BigQuery dry_run, Vertex AI, Pub/Sub, Secret Manager
│   ├── services/                   # Use-case orchestrators (Gateway, Budget, Cache, SQLGuard)
│   ├── api/                        # FastAPI routers, middleware, Pydantic boundary schemas
│   └── telemetry/                  # Structured JSON logging + OTel gen_ai.* instrumentation
├── warehouse/dbt/                  # dbt Core project (DuckDB local / BigQuery GCP targets)
├── infra/
│   ├── docker/                     # docker-compose.yml, OTel, Prometheus, Grafana provisioning
│   └── terraform/gcp/              # Validated GCP IaC modules (<30-min deploy)
├── evals/                          # Golden datasets + CI eval runners
├── benchmarks/                     # Reproducible 5,000-request replay benchmark
└── tests/                          # unit/, integration/, contract/
```

### Hexagonal Boundary Rules (Strictly Enforced)
- `src/finops/domain/` MUST have **zero imports** from `fastapi`, `redis`, `psycopg`, `duckdb`, `google.cloud`, or `httpx`.
- `src/finops/services/` MAY depend only on `domain/` and `ports/` — NEVER on `adapters/local/` or `adapters/gcp/`.
- Concrete adapters are wired solely in `src/finops/api/container.py` based on `CLOUD_PROVIDER` (`local` | `gcp`).

### Canonical Code Style Example
```python
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True, slots=True)
class BudgetReservation:
    reservation_id: str
    tenant_id: str
    reserved_usd: Decimal
    remaining_usd: Decimal


class BudgetStore(Protocol):
    async def reserve(
        self,
        *,
        tenant_id: str,
        reservation_id: str,
        estimated_usd: Decimal,
        monthly_cap_usd: Decimal,
        ttl_seconds: int,
    ) -> BudgetReservation:
        """Atomically reserve estimated spend before upstream LLM execution."""
        ...
```

### Mandatory Coding Rules
- Use `Decimal` (or integer micro-dollars `int`, 1 USD = `1_000_000` micro-USD) for all money math — **NEVER `float`** in billing, budget, or ledger calculations.
- All I/O on the request hot path must be `async` with explicit connect/read timeouts; never block the event loop with synchronous DB, embedding, or HTTP calls (run CPU-bound FastEmbed ONNX in a bounded `ThreadPoolExecutor`).
- Validate external input and third-party provider responses **only at system boundaries** (`api/` and `adapters/`).
- Never log raw API keys, prompt bodies, or PII in logs, traces, or metrics. Use `request_id` + `entry_point` on every structured log line.

---

## 6. Three-Tier Boundaries

- **ALWAYS DO:**
  - Read `CONSTRAINTS.md`, the relevant section of `SPEC.md`, and the active task in `tasks/todo.md` before editing.
  - Scope semantic cache keys and vector searches strictly by `tenant_id` (plus `system_prompt_hash`, `model_policy_id`, `tools_hash`, `temperature_bucket`).
  - Write unit/contract tests first and run `make check-fast` after every edit and `make test` before marking a task complete.
  - Propagate `request_id`, `tenant_id` (logs/traces only — NEVER as a Prometheus metric label!), and `entry_point`.
  - Update ADRs or `SPEC.md` first when an architectural decision changes.
- **ASK FIRST:**
  - Adding a new runtime dependency to `pyproject.toml`.
  - Changing public REST/SSE API schemas, error codes, or Postgres/dbt table schemas after Phase 1.
  - Modifying `CONSTRAINTS.md`, CI workflows (`.github/workflows/ci.yml`), or Terraform IAM policies.
  - Changing the default semantic cache similarity threshold or entity-guard rules.
- **NEVER DO:**
  - Commit secrets, `.env` files, real API keys, or unredacted customer prompts.
  - Import `google.cloud.*` directly inside `domain/` or `services/`.
  - Perform synchronous DuckDB/BigQuery writes inside `/v1/chat/completions` hot path.
  - Use `float` for currency/spend accounting or non-atomic `GET -> CHECK -> SET` for budget/rate limits.
  - Add `# noqa`, `# type: ignore`, `@pytest.mark.skip`, or delete failing assertions to get a green build.
  - Silently weaken thresholds or ship unverified work.

---

## 7. Context Packing & Session Handoff Protocol

When switching tasks or ending a session (per `context-engineering`):
1. Load only: `AGENTS.md` + `PROJECT_CONTEXT.md` + `STATUS.md` + `CONSTRAINTS.md` + the single relevant module section of `SPEC.md` + the 2–5 files listed in the active task of `tasks/todo.md` (<2,000 lines total working context).
2. Before ending a session at a task boundary, update `STATUS.md`, `PROJECT_CONTEXT.md` (if architecture/invariants changed), and `tasks/todo.md` with:
   - Completed task checkboxes
   - Exact verification commands run and pass/fail outcomes
   - Any newly discovered risks or open questions (never leave silent TODOs in code)
3. On resuming in a fresh session, check `git status`, `tasks/todo.md`, and re-run `make check-fast` before making new edits.

---

## 8. Git & GitHub Pull Request Workflow (Mandatory)

- **Trunk-Based Development:** Keep `main` always green and deployable. Never commit directly to `main` after initial repo bootstrap.
- **Small Atomic Commits:** Each commit must do one logical thing (target ~50–300 lines) using Conventional Commits (`feat:`, `fix:`, `docs:`, `chore:`, `test:`, `refactor:`). Never mix formatting, refactors, and features in one commit.
- **One Focused PR per Logical Slice:** Every doc update, task, or vertical feature slice ships on a short-lived branch (`docs/*`, `feat/*`, `fix/*`, `chore/*`) via a Pull Request with a clear summary, verification evidence, and scope checklist.
- **Preserve Commit History:** Merge approved PRs with standard merge (`gh pr merge --merge --delete-branch`) rather than squashing, preserving clean incremental commits and accurate PR/commit traceability.
- **Pre-Commit Hygiene:** Never commit `.env`, secrets, build artifacts, or failing checks; inspect `git diff --staged` before every commit.
