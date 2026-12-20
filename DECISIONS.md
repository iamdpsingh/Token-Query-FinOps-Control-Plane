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
| **D-007** | **V1 Admin UI Surface (`Q-001` Resolved)** | Pre-provisioned Grafana FinOps dashboard + lightweight single-page Playground/Policy Console styled with `DESIGN.md` | [DESIGN.md](./DESIGN.md) |
| **D-008** | **Default Local LLM Upstream (`Q-002` Resolved)** | Deterministic zero-dependency Mock LLM default for 60s `make demo` & CI, with `LLM_BACKEND=ollama` opt-in profile | [SPEC.md](./SPEC.md) |
| **D-009** | **Default Redis Outage Degraded Policy (`Q-003` Resolved)** | `fail_closed` (`HTTP 503`) for hard-cap budgets (opt-in `local_fallback` per tenant) and `fail_open` (`BYPASS_DEGRADED`) for semantic cache | [docs/SYSTEM_DESIGN.md](./docs/SYSTEM_DESIGN.md) |
| **D-010** | **Core Architecture Decisions (`P-001`–`P-006` Approved)** | Approved 2-tier guarded `pgvector` semantic cache + local ONNX, atomic Redis Lua Reserve-Execute-Reconcile + async outbox ledger, hybrid sargable `sqlglot` + `dry_run` guard, OTel `gen_ai.*`, `DESIGN.md`, and modular monolith | [ADR-001](./docs/decisions/ADR-001-hexagonal-adapter-gcp-portability.md)–[ADR-004](./docs/decisions/ADR-004-sqlglot-sargable-ast-and-dryrun-cost-guard.md) |

---

## 2. Proposed Decisions (Pending Product Owner Sign-Off)

*All V1 proposed architecture decisions (`P-001`–`P-006`) have been approved and promoted to `D-010` on 2026-12-19.*

---

## 3. Explicit Working Assumptions

1. **Runtime Environment:** Development and local demo target Python 3.12+ with Docker Desktop / Docker Engine v2 on macOS/Linux (≥4 GB RAM available for Postgres+pgvector, Redis, FastEmbed ONNX, Prometheus, Grafana).
2. **Primary Cloud Swap Target:** GCP (`Cloud Run`, `Cloud Memorystore`, `Cloud SQL + pgvector`, `BigQuery`, `Vertex AI`, `Cloud Pub/Sub`, `Secret Manager`) is the only V1 cloud IaC target; AWS/Azure adapters defer to V2.
3. **LLM API Standard:** Clients integrate via OpenAI-compatible `POST /v1/chat/completions` (sync JSON and SSE `stream: true`); Vertex AI Gemini responses are normalized to the same OpenAI-compatible contract at the adapter boundary.
4. **SQL Warehouse Scope:** V1 enforces read-only analytical `SELECT`/`WITH` governance for DuckDB (local) and BigQuery (GCP) dialects; Snowflake and Databricks SQL adapters defer to V2.
5. **Solo Developer + Multi-Agent Execution:** Tasks in `tasks/todo.md` are sized to ≤5 files so a single engineer or coding agent can verify, commit, and merge each vertical slice cleanly.

---

## 4. Unresolved Questions

*None — `Q-001`, `Q-002`, and `Q-003` resolved on 2026-12-19 (`D-007`–`D-009`).*

---

## 5. Architecture Decision Records (ADR Index)

- [ADR-001: Hexagonal Ports & Adapters for \$0 Local-First and <30-Minute GCP Portability](./docs/decisions/ADR-001-hexagonal-adapter-gcp-portability.md) — `Accepted`
- [ADR-002: Tenant-Isolated `pgvector` Semantic Cache with Local ONNX Embeddings and Entity/Slot Guards](./docs/decisions/ADR-002-semantic-cache-isolation-and-entity-guards.md) — `Accepted`
- [ADR-003: Atomic Redis Lua Reserve-Execute-Reconcile Budgets & Async Outbox FinOps Ledger](./docs/decisions/ADR-003-atomic-budget-reserve-reconcile-and-async-ledger.md) — `Accepted`
- [ADR-004: Hybrid `sqlglot` Sargable AST Analysis + Warehouse `dry_run` with Non-Mutating Rewrite Suggestions](./docs/decisions/ADR-004-sqlglot-sargable-ast-and-dryrun-cost-guard.md) — `Accepted`

---

## 6. Append-Only Decision Change Log

- **2026-12-18:** Initialized `DECISIONS.md` capturing locked V1 boundaries (`D-001`–`D-006`), proposed architecture decisions (`P-001`–`P-006`), working assumptions, ADR index, and Phase 1 approval gate questions (`Q-001`–`Q-003`).
- **2026-12-19:** Product owner authorized Phase 1 build with recommended defaults (`D-007`–`D-010`) and switched GitHub workflow to agent-raised PRs merged by owner.
- **2026-12-20:** Completed all 4 Phases (`T1`–`T16`), patched `pytest` CVE (`GHSA-6w46-j5rx-g56g` -> `9.2.0`), added production multi-stage `Dockerfile`, reconciled all docs with shipped V1 contracts, and published the Non-Technical & Integration Setup Guide (`docs/SETUP_AND_INTEGRATION_GUIDE.md`).
