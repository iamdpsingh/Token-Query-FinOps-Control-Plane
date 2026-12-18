# Aegis — Token & Query FinOps Control Plane

**Unified AI Token Governance + Data Warehouse SQL Cost Interceptor — 100% Local-First (\$0 Docker Compose), <30-Minute GCP-Portable (Terraform + Hexagonal Adapters).**

Aegis protects AI startups and data-intensive engineering teams from the two fastest-growing cloud margin leaks: runaway LLM inference spend and unpartitioned analytical SQL full-table scans. It intercepts both traffic streams before money is burned, enforces hard per-tenant dollar caps atomically, and unifies everything into a single dbt **Tenant Unit-Economics Ledger**.

---

## Why Aegis Exists (The Commercial Wedge)

| Capability | Typical OSS Proxy (LiteLLM) | Enterprise SaaS Gateway (Portkey) | Warehouse FinOps Tools | **Aegis Control Plane** |
|---|---|---|---|---|
| OpenAI/Vertex Drop-in Gateway (Sync + SSE) | Yes | Yes | No | **Yes** |
| Tenant-Isolated Semantic Cache + Entity/Slot Guard | Basic / Manual | Managed SaaS | No | **Yes (Local ONNX + pgvector HNSW)** |
| Atomic Reserve-Execute-Reconcile Hard Budgets | Partial | Yes | No | **Yes (Redis Lua Micro-USD)** |
| Warehouse SQL Cost Guard (`sqlglot` + `dry_run`) | No | No | Partial | **Yes (Sargable AST + Rewrite Diff)** |
| Unified LLM + SQL Tenant Unit-Economics dbt Mart | No | No | No | **Yes (`mart_tenant_unit_economics`)** |
| \$0 Local Docker Demo + <30-Min GCP Terraform Swap | Partial | No (SaaS Lock-in) | No | **Yes (Hexagonal Ports & Adapters)** |

---

## Architecture at a Glance

- **Hot Path (p95 Overhead Target ≤ 35ms):** FastAPI Gateway → SHA-256 Auth & Atomic Idempotency → Redis Lua Sliding-Window Rate Limit + Micro-USD Budget Reserve → L1 Redis Exact Cache → L2 Tenant-Scoped `pgvector` HNSW + Local FastEmbed ONNX + Entity/Temporal/Numeric/Negation Guard + Single-Flight Coalescing → Complexity Router + Per-Provider Circuit Breakers → Sync/SSE Streaming Upstream.
- **SQL Cost Interceptor:** `sqlglot` Multi-Dialect Sargable CNF Partition Analyzer + `SELECT *` / `CROSS JOIN` / DML Guard + DuckDB `EXPLAIN` (local) / BigQuery `dry_run=True` + 10 MiB minimum billing (GCP) + Safe Non-Mutating Rewrite Suggester.
- **Cold Path & Observability:** Non-blocking Redis Streams (local) / Cloud Pub/Sub (GCP) → Batched Idempotent `LedgerWorker` → DuckDB / BigQuery → dbt Core (`fct_llm_spend`, `fct_warehouse_scans`, `mart_tenant_unit_economics`) + OpenTelemetry GenAI (`gen_ai.*`) Traces & Grafana Dashboard.

---

## Documentation & Engineering Contract Index

All architecture, research, specifications, ADRs, and agent governance contracts live in this repository:

| Document | Purpose |
|---|---|
| [AGENTS.md](./AGENTS.md) & [CLAUDE.md](./CLAUDE.md) | Persistent engineering operating contract, Hexagonal boundary rules, commands, and session handoff protocol |
| [PROJECT_CONTEXT.md](./PROJECT_CONTEXT.md) & [STATUS.md](./STATUS.md) | Compact multi-agent onboarding context pack and live phase/blocker/handoff status tracker |
| [CONSTRAINTS.md](./CONSTRAINTS.md) | Mechanically enforced quality bar (static types, lint, secrets, coverage, Semgrep, OSV, Terraform, Golden Eval gates) |
| [SPEC.md](./SPEC.md) | Master V1 product specification, scope boundaries, V2 deferred backlog, and open decisions |
| [DECISIONS.md](./DECISIONS.md) | Root decision register separating Approved Decisions, Proposed Decisions, Assumptions, and Open Questions |
| [FLOW.md](./FLOW.md) | End-to-end visual flows (onboarding, LLM hot path, SQL interception, cold-path ledger, failure recovery, PR loop) |
| [spec/capability-map.md](./spec/capability-map.md) | Non-cyclic 6-module capability DAG and bottom-up build order |
| [DESIGN.md](./DESIGN.md) | Linear-inspired dark FinOps visual design system (surface ladder, WCAG AA contrast, tabular-nums ledger styling) |
| [docs/RESEARCH_AND_LEAK_AUDIT.md](./docs/RESEARCH_AND_LEAK_AUDIT.md) | Market positioning, ROI math, and **12-Leak Production Gap Audit** sealing real-world gateway & SQL failure modes |
| [docs/SYSTEM_DESIGN.md](./docs/SYSTEM_DESIGN.md) | Back-of-the-envelope capacity/latency math, Mermaid flows, CAP/PACELC model, circuit breakers, degraded modes, STRIDE threat model |
| [docs/API_CONTRACTS.md](./docs/API_CONTRACTS.md) | Contract-first REST/SSE specs, `APIError` envelope, Python `Protocol` ports, Postgres DDL, and dbt mart schemas |
| [docs/OBSERVABILITY_AND_RUNBOOKS.md](./docs/OBSERVABILITY_AND_RUNBOOKS.md) | On-call questions, structured JSON logs, OTel GenAI (`gen_ai.*`), bounded-cardinality metrics, SLO alerts, and 4 runbooks |
| [docs/EVALS_AND_BENCHMARKS.md](./docs/EVALS_AND_BENCHMARKS.md) | 500-prompt semantic cache drift eval, 100-query adversarial SQL eval, and 5,000-request replay benchmark |
| [docs/decisions/](./docs/decisions/) | Architecture Decision Records: [ADR-001](./docs/decisions/ADR-001-hexagonal-adapter-gcp-portability.md) · [ADR-002](./docs/decisions/ADR-002-semantic-cache-isolation-and-entity-guards.md) · [ADR-003](./docs/decisions/ADR-003-atomic-budget-reserve-reconcile-and-async-ledger.md) · [ADR-004](./docs/decisions/ADR-004-sqlglot-sargable-ast-and-dryrun-cost-guard.md) |
| [tasks/plan.md](./tasks/plan.md) & [tasks/todo.md](./tasks/todo.md) | 4-phase vertical-slice implementation plan and 16 executable S/M tasks with verification checkpoints |

---

## Planned Quick Start (Post-Phase 1 Implementation)

```bash
# 1. Start local $0 infrastructure (Postgres+pgvector, Redis, OTel, Prometheus, Grafana)
make up

# 2. Run 60-second reproducible end-to-end demo (LLM + SQL traffic + dbt marts)
make demo

# 3. Run Golden Evals & 5,000-request replay benchmark
make eval
make benchmark

# 4. Run full quality contract (lint, mypy --strict, gitleaks, pytest, dbt, terraform validate)
make check-full
```

---

## Current Project Status

- **Phase 0 (Research, Leak Audit, Architecture, Spec & Agent Workflow Contracts):** **Complete — Ready for Spec Approval**
- **Phase 1–4 (Code, dbt, Terraform, Evals, Benchmarks):** Pending approval of [SPEC.md](./SPEC.md) open questions.

---

## Security, Contributing & License

- **Security Policy:** See [SECURITY.md](./SECURITY.md) for private vulnerability disclosure and built-in multi-tenant isolation controls.
- **Contributing:** See [CONTRIBUTING.md](./CONTRIBUTING.md) for local setup, Trunk-Based PR workflow, and mandatory CI quality gates.
- **License:** Licensed under the [Apache License 2.0](./LICENSE) — **Copyright © 2026 Dhruv Pratap Singh ([@iamdpsingh](https://github.com/iamdpsingh))**.
