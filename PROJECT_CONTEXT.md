# PROJECT_CONTEXT.md — Compact Multi-Agent Onboarding & Context Pack

> **Purpose (Token & Context Optimization):** Read this file + `AGENTS.md` + `CONSTRAINTS.md` + `STATUS.md` at the start of every fresh session. It gives any coding agent (Antigravity, Claude Code, Codex, Cursor) complete architectural context in under 120 lines without flooding the context window. Update at the end of every milestone.

---

## 1. Product Snapshot

- **Product:** **Aegis — Token & Query FinOps Control Plane** (`Token-Query-FinOps-Control-Plane`)
- **Owner:** Dhruv Pratap Singh ([@iamdpsingh](https://github.com/iamdpsingh)) · License: Apache-2.0
- **Core Value Prop:** Self-hostable, **100% local-first (\$0 Docker Compose)** and **<30-minute GCP-portable** control plane unifying **LLM Token Governance** (OpenAI/Vertex gateway, tenant-isolated semantic caching, complexity routing, atomic hard caps) and **Data Warehouse SQL Cost Interception** (`sqlglot` sargable AST + DuckDB/BigQuery `dry_run`) into one **dbt Tenant Unit-Economics Ledger**.
- **Current Stage:** **V1 Complete & Release Ready (`T1`–`T16` shipped)** — `make check-fast`, `make test` (`86.61%` cov), `make eval` (`0.00%` leaks, `0.00%` guarded drift, `100%` SQL catch), `make benchmark` (`p95 = 11.14 ms`, `99.60%` savings), `make demo` (`0.06s`), `make tf-validate`, and GitHub Actions CI (`gitleaks` + `osv-scanner` 0 CVEs) all green.

---

## 2. Architecture & Non-Negotiable Invariants

- **Pattern:** Hexagonal Ports & Adapters (Modular Monolith FastAPI Control Plane + separate async `LedgerWorker`).
- **Cloud Swap:** Single env var `CLOUD_PROVIDER=local|gcp` wired exclusively in `src/finops/api/container.py`.
- **Layer Isolation (Enforced by `import-linter`):**
  - `src/finops/domain/` → Pure Python, **zero** I/O or cloud SDK imports.
  - `src/finops/services/` → Depends only on `domain/` and `ports/`, **never** on `adapters/local/` or `adapters/gcp/`.
- **6-Module Acyclic Build Order ([spec/capability-map.md](./spec/capability-map.md)):**
  1. `core-contracts` → 2. `budget-and-ratelimit` ∥ `semantic-cache` → 3. `llm-gateway` ∥ `sql-cost-guard` → 4. `finops-ledger-and-obs`

### Critical Production Rules (Zero-Error Standard)
1. **Money Math:** Integer micro-USD (`1 USD = 1_000_000`) or `Decimal` ONLY — **never `float`**.
2. **Budget Atomicity:** Atomic Redis Lua **Reserve → Execute → Reconcile** with 120s lease TTL + `try...finally` SSE disconnect settlement — **never** non-atomic `GET -> CHECK -> SET`.
3. **Tenant Cache Isolation:** Every L1 Redis and L2 `pgvector` HNSW lookup MUST bind `tenant_id` + `cache_scope_key` (hashing `tenant_id`, `system_prompt_hash`, `model_policy_id`, `tools_hash`, `response_format_hash`, `temperature_bucket`, `conversation_prefix_hash`) + deterministic Entity/Temporal/Numeric/Negation slot guard (`0.0%` cross-tenant leak gate).
4. **Latency Budget:** Gateway control-plane overhead **p95 ≤ 35ms** (L1 Redis exact hit ~3ms; L2 local CPU FastEmbed ONNX + `pgvector` HNSW ~15–30ms). **Never** write synchronously to DuckDB/BigQuery on the hot path (use Redis Streams / Pub/Sub async outbox).
5. **SQL Governance:** Read-only `SELECT`/`WITH` only; enforce **sargable CNF** partition predicates (reject `DATE(col)`, `CAST(col)`, `OR` pruning traps); apply BigQuery **10 MiB minimum billing per table**; return non-mutating safe rewrite diffs.
6. **Security & Privacy:** SHA-256 hashed API keys (`fcp_live_...`), `LOG_PROMPT_CONTENT=false`, bounded Prometheus label cardinality (no `tenant_id`/`request_id` metric labels), server-side `ALLOWED_UPSTREAM_HOSTS` allowlist.

---

## 3. Fast File Pointer Map (Retrieve Only What Your Task Needs)

| Need | Exact File |
|---|---|
| Plain-English running, saving & integration setup guide | [docs/SETUP_AND_INTEGRATION_GUIDE.md](./docs/SETUP_AND_INTEGRATION_GUIDE.md) |
| Engineering rules, style, commands, PR cadence | [AGENTS.md](./AGENTS.md) |
| Mechanically enforced lint/test/security/eval gates | [CONSTRAINTS.md](./CONSTRAINTS.md) |
| Current milestone, blockers & next task | [STATUS.md](./STATUS.md) |
| Approved vs Proposed decisions & open questions | [DECISIONS.md](./DECISIONS.md) |
| Master V1 spec & Done criteria | [SPEC.md](./SPEC.md) |
| Visual end-to-end system/data/failure/PR flows | [FLOW.md](./FLOW.md) |
| 12 production leaks & competitive positioning | [docs/RESEARCH_AND_LEAK_AUDIT.md](./docs/RESEARCH_AND_LEAK_AUDIT.md) |
| Capacity/latency math, CAP, CBs, STRIDE threat model | [docs/SYSTEM_DESIGN.md](./docs/SYSTEM_DESIGN.md) |
| HTTP/SSE schemas, 7 Python `Protocol` ports, DDL, dbt | [docs/API_CONTRACTS.md](./docs/API_CONTRACTS.md) |
| OTel `gen_ai.*`, bounded metrics, SLO alerts, runbooks | [docs/OBSERVABILITY_AND_RUNBOOKS.md](./docs/OBSERVABILITY_AND_RUNBOOKS.md) |
| 500-prompt cache eval, 100-SQL eval, 5k benchmark | [docs/EVALS_AND_BENCHMARKS.md](./docs/EVALS_AND_BENCHMARKS.md) |
| Visual tokens for Grafana & Admin UI | [DESIGN.md](./DESIGN.md) |
| Phased plan & 16 executable S/M tasks | [tasks/plan.md](./tasks/plan.md) & [tasks/todo.md](./tasks/todo.md) |

---

## 4. External Agent Handoff Contract

Before delegating a task to any coding agent, provide ONLY:
1. Task ID from [tasks/todo.md](./tasks/todo.md) + acceptance criteria
2. Exact 2–5 files to inspect/edit
3. Applicable constraints from [CONSTRAINTS.md](./CONSTRAINTS.md)
4. Required verification commands (`make check-fast`, focused `pytest`, etc.)

Never allow two agents to edit overlapping files concurrently without separate git worktrees.
