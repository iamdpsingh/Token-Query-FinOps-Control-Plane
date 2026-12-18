# Implementation Plan: Aegis — Token & Query FinOps Control Plane (V1)

> **Status:** DRAFT — Awaiting Human Approval of [SPEC.md](../SPEC.md) and [spec/capability-map.md](../spec/capability-map.md) before any code is written.  
> **Source Spec:** [SPEC.md](../SPEC.md)  
> **Task List Target:** [tasks/todo.md](./todo.md)

---

## 1. Overview

This plan breaks the V1 build into **4 dependency-ordered vertical phases (16 focused S/M tasks, ≤5 files each)** matching the acyclic module DAG in [spec/capability-map.md](../spec/capability-map.md) and the 21-day delivery cadence. Every phase ends with a hard verification checkpoint where `CONSTRAINTS.md` gates must pass before moving forward.

---

## 2. Key Architecture Decisions Driving Order

1. **Foundation First (`core-contracts` + Local Docker Infra):** Establishing pure domain models, micro-USD math, Hexagonal `Protocol` ports, `import-linter`, and Docker Compose (`Postgres + pgvector`, `Redis 7`, `OTel`, `Prometheus`, `Grafana`) in Phase 1 unlocks parallel development of Phase 2 modules and guarantees fast feedback loops from Day 1.
2. **High-Risk Concurrency & Isolation Early:** Atomic Redis Lua Reserve-Execute-Reconcile budgets and tenant-scoped `pgvector` HNSW + Entity/Slot guards carry the highest financial/security risk; we build and stress-test them with integration tests in Phase 2 before wiring the full gateway.
3. **Sync + Streaming Parity & SQL Sargability Together:** Phase 3 completes both revenue-facing surfaces (`/v1/chat/completions` sync + SSE + circuit breakers and `/v1/sql/analyze` + `/v1/sql/execute` with sargable `sqlglot` AST + DuckDB/BigQuery `dry_run`).
4. **Proof Before Launch:** Phase 4 wires the async outbox ledger worker, dbt FinOps marts, GCP Terraform + GitHub Actions CI, 500-prompt + 100-SQL golden eval gates, and the 5,000-request benchmark so every claim in `README.md` is backed by live reproducible numbers.

---

## 3. Phased Schedule & Parallelization Map

| Phase | Days | Modules | Tasks | Parallelization |
|---|---|---|---|---|
| **Phase 1: Foundation & Infra** | Days 1–4 | `core-contracts`, Docker & CI scaffold | T1 → T2 → T3 | Sequential (sets shared contracts) |
| **Phase 2: Money & Cache Engines** | Days 5–9 | `budget-and-ratelimit` ∥ `semantic-cache` | (T4 → T5) ∥ (T6 → T7) | **Parallelizable** (zero cross-imports) |
| **Phase 3: Gateway & SQL Guard** | Days 10–15 | `llm-gateway` ∥ `sql-cost-guard` | (T8 → T9 → T10) ∥ (T11 → T12) | **Parallelizable** after Phase 2 |
| **Phase 4: Ledger, GCP IaC & Proof** | Days 16–21 | `finops-ledger-and-obs` | T13 → T14 → T15 → T16 | T14 (dbt) & T15 (Terraform/CI) parallelizable |

---

## 4. Risks & Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| FastEmbed ONNX model cold-start or CPU saturation breaks ≤35ms p95 overhead | High | Warm up ONNX session on FastAPI `lifespan` startup; run inference in bounded `ThreadPoolExecutor` with `FASTEMBED_QUEUE_LIMIT` load shedding (fail-open to upstream) |
| `pgvector` HNSW index degrades under strict `tenant_id + scope` filter selectivity | High | Enable `pgvector` ≥0.8 iterative index scans (`hnsw.iterative_scan = relaxed_order`), composite B-tree index on `(tenant_id, cache_scope_key, expires_at)`, and benchmark at 50k rows in Phase 4 |
| SSE client disconnect leaves budget reservation leaked in Redis | High | Wrap SSE generator in `try...finally` reconciliation with token fallback estimator + 120s reservation lease TTL reaper |
| `sqlglot` AST edge cases (nested CTEs, subqueries, dialect quirks) cause false blocks | Medium | Build 100-query adversarial eval suite early and enforce `≤2%` false-positive CI gate |
| GCP adapters drift from Local adapters because no live GCP credits exist | Medium | Enforce shared `Protocol` contract tests in `tests/contract/` using stubbed GCP SDK transports + run `terraform fmt/validate` + `tflint` on every PR |

---

## 5. Open Questions (Inherited from `SPEC.md`)

1. Confirm V1 Admin UI scope: **Grafana + REST Admin API only**, OR also a **minimal single-page Playground/Policy Console** styled with [DESIGN.md](../DESIGN.md)?
2. Confirm `make demo` default LLM backend: **deterministic zero-dependency Mock LLM** (with optional `LLM_BACKEND=ollama` profile)?
3. Confirm default Redis outage policy: **`fail_closed` (HTTP 503)** for hard-cap tenants and **`fail_open`** for semantic cache?
