# DECISIONS.md — Master Decision & Assumption Register

> **Purpose:** Single root-level source of truth distinguishing **Approved Decisions**, **Proposed Decisions**, **Assumptions**, and **Unresolved Questions** for **Aegis — Token & Query FinOps Control Plane (V1)**. Never treat a *Proposed* item or *Assumption* as approved until explicitly signed off by the product owner.

---

## 1. Approved Decisions (Locked for V1)

These decisions are explicitly authorized by the project blueprint and user directives:

| ID | Decision | Rationale | Reference |
|---|---|---|---|
| **D-001** | **Project 1 First (`Token & Query FinOps Control Plane`)** | Highest leverage across AI Startups, AI Infra, and Senior Data Engineering roles + clearest B2B ROI wedge | [SPEC.md](./SPEC.md) |
| **D-002** | **100% Local-First (\$0) + <30-Minute GCP Portability** | Must run, test, and benchmark locally at \$0 via Docker Compose while swapping cleanly to GCP via `CLOUD_PROVIDER=gcp` + validated Terraform | [ADR-001](./docs/decisions/ADR-001-hexagonal-adapter-gcp-portability.md) |
| **D-003** | **Hexagonal Ports & Adapters Architecture** | Strict zero-I/O `domain/` and SDK-free `services/` enforced by `import-linter` so Local ↔ GCP adapters never leak | [ADR-001](./docs/decisions/ADR-001-hexagonal-adapter-gcp-portability.md) |
| **D-004** | **Trunk-Based GitHub Workflow with Small Atomic Commits & PRs** | Every logical unit ships on a short-lived branch with Conventional Commits and merges via `gh pr merge --merge --delete-branch` | [AGENTS.md §8](./AGENTS.md#8-git--github-pull-request-workflow-mandatory) |
| **D-005** | **Mechanically Enforced Quality Contract (`CONSTRAINTS.md`)** | Zero `# noqa`/`# type: ignore`, `mypy --strict`, `ruff`, `gitleaks --redact`, `pytest ≥85%`, `semgrep`, `osv-scanner`, `dbt test`, `terraform validate`, Golden Eval CI gates | [CONSTRAINTS.md](./CONSTRAINTS.md) |
| **D-006** | **Commercial Zero-Error Security & Isolation Standard** | Strict multi-tenant isolation (`tenant_id + cache_scope_key`), SHA-256 hashed API keys, PII-free telemetry (`LOG_PROMPT_CONTENT=false`), integer micro-USD currency math | [docs/RESEARCH_AND_LEAK_AUDIT.md](./docs/RESEARCH_AND_LEAK_AUDIT.md) |

---

## 2. Proposed Decisions (Awaiting Product Owner Sign-Off Before Phase 1 Code)

These architectural and product decisions are recommended by Senior Architecture Review and documented in detail in our ADRs and `SPEC.md`:

| ID | Proposed Decision | Key Trade-Off | Reference | Status |
|---|---|---|---|---|
| **P-001** | **2-Tier Semantic Cache (L1 Redis Exact + L2 `pgvector` HNSW) with Local FastEmbed ONNX (`BAAI/bge-small-en-v1.5`) + Deterministic Entity/Slot Guard** | Adds ~120 MB ONNX model to container image in exchange for ~7–13ms CPU embeddings (\$0 API fee) and ≤1.5% semantic drift | [ADR-002](./docs/decisions/ADR-002-semantic-cache-isolation-and-entity-guards.md) | `Proposed` |
| **P-002** | **Atomic Redis Lua Reserve-Execute-Reconcile Budgets + Async Outbox Ledger (`Redis Streams` local / `Cloud Pub/Sub` GCP)** | Introduces 120s lease reaper + 1–5s eventual dashboard lag in exchange for 0% concurrent budget overrun and zero DuckDB write-lock contention | [ADR-003](./docs/decisions/ADR-003-atomic-budget-reserve-reconcile-and-async-ledger.md) | `Proposed` |
| **P-003** | **Hybrid `sqlglot` Sargable CNF AST Analyzer + DuckDB `EXPLAIN` / BigQuery `dry_run` (+10 MiB min billing) with Non-Mutating Rewrite Suggestions** | Requires maintaining table catalog metadata locally; preserves 100% analyst trust by never silently altering executed SQL | [ADR-004](./docs/decisions/ADR-004-sqlglot-sargable-ast-and-dryrun-cost-guard.md) | `Proposed` |
| **P-004** | **OpenTelemetry GenAI (`gen_ai.*`) Semantic Conventions + Bounded-Cardinality Prometheus Metrics** | Forbids `tenant_id`/`request_id` as Prometheus labels (kept in logs/traces only) to prevent time-series cardinality explosion | [docs/OBSERVABILITY_AND_RUNBOOKS.md](./docs/OBSERVABILITY_AND_RUNBOOKS.md) | `Proposed` |
| **P-005** | **Linear-Inspired Dark FinOps Design System (`DESIGN.md`)** | Standardizes Grafana panels and Admin UI on `#010102`/`#0f1011` surface ladder, `#5e6ad2` focus accent, and `JetBrains Mono` `tabular-nums` | [DESIGN.md](./DESIGN.md) | `Proposed` |
| **P-006** | **Modular Monolith Control Plane for V1** | Single FastAPI deployment + separate `LedgerWorker` process instead of premature microservices; scales horizontally behind Cloud Run | [docs/SYSTEM_DESIGN.md](./docs/SYSTEM_DESIGN.md) | `Proposed` |

---

## 3. Explicit Working Assumptions

1. **Runtime Environment:** Development and local demo target Python 3.12+ with Docker Desktop / Docker Engine v2 on macOS/Linux (≥4 GB RAM available for Postgres+pgvector, Redis, FastEmbed ONNX, Prometheus, Grafana).
2. **Primary Cloud Swap Target:** GCP (`Cloud Run`, `Cloud Memorystore`, `Cloud SQL + pgvector`, `BigQuery`, `Vertex AI`, `Cloud Pub/Sub`, `Secret Manager`) is the only V1 cloud IaC target; AWS/Azure adapters defer to V2.
3. **LLM API Standard:** Clients integrate via OpenAI-compatible `POST /v1/chat/completions` (sync JSON and SSE `stream: true`); Vertex AI Gemini responses are normalized to the same OpenAI-compatible contract at the adapter boundary.
4. **SQL Warehouse Scope:** V1 enforces read-only analytical `SELECT`/`WITH` governance for DuckDB (local) and BigQuery (GCP) dialects; Snowflake and Databricks SQL adapters defer to V2.
5. **Solo Developer + Multi-Agent Execution:** Tasks in `tasks/todo.md` are sized to ≤5 files so a single engineer or coding agent can verify, commit, and merge each vertical slice cleanly.

---

## 4. Unresolved Questions (Decision Gate for Phase 1)

| ID | Question | Options | Recommended Default |
|---|---|---|---|
| **Q-001** | **V1 Admin UI Surface** | (A) Pre-provisioned Grafana + REST Admin API only · (B) Grafana + lightweight single-page Playground/Policy Console styled with `DESIGN.md` | **Option B** (stronger live B2B/recruiter demo) |
| **Q-002** | **Default Local LLM Upstream for `make demo`** | (A) Deterministic zero-dependency Mock LLM default + optional `LLM_BACKEND=ollama` profile · (B) Require local Ollama weights download | **Option A** (60s reproducible offline demo & CI) |
| **Q-003** | **Default Behavior When Redis Is Down** | (A) `fail_closed` (`HTTP 503`) for hard-cap budgets + `fail_open` for semantic cache · (B) `local_fallback` in-memory bucket by default | **Option A** (protects hard spend guarantee; `local_fallback` remains opt-in per tenant) |

---

## 5. Architecture Decision Records (ADR Index)

- [ADR-001: Hexagonal Ports & Adapters for \$0 Local-First and <30-Minute GCP Portability](./docs/decisions/ADR-001-hexagonal-adapter-gcp-portability.md) — `Accepted`
- [ADR-002: Tenant-Isolated `pgvector` Semantic Cache with Local ONNX Embeddings and Entity/Slot Guards](./docs/decisions/ADR-002-semantic-cache-isolation-and-entity-guards.md) — `Accepted`
- [ADR-003: Atomic Redis Lua Reserve-Execute-Reconcile Budgets & Async Outbox FinOps Ledger](./docs/decisions/ADR-003-atomic-budget-reserve-reconcile-and-async-ledger.md) — `Accepted`
- [ADR-004: Hybrid `sqlglot` Sargable AST Analysis + Warehouse `dry_run` with Non-Mutating Rewrite Suggestions](./docs/decisions/ADR-004-sqlglot-sargable-ast-and-dryrun-cost-guard.md) — `Accepted`

---

## 6. Append-Only Decision Change Log

- **2026-12-18:** Initialized `DECISIONS.md` capturing locked V1 boundaries (`D-001`–`D-006`), proposed architecture decisions (`P-001`–`P-006`), working assumptions, ADR index, and Phase 1 approval gate questions (`Q-001`–`Q-003`).
