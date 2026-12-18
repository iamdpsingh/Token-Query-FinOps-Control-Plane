# ADR-003: Atomic Redis Lua Reserve-Execute-Reconcile Budgets & Async Outbox FinOps Ledger

## Status
Accepted

## Date
2026-12-18

## Context
A FinOps Control Plane makes two hard commercial promises:
1. **Strict Spend Protection:** A tenant with a \$500 monthly cap must not blow past \$500 when 50 concurrent requests hit the gateway simultaneously.
2. **Invisible Overhead & Exact Analytics:** Recording every LLM and SQL event for dbt unit-economics marts (`fct_llm_spend`, `fct_warehouse_scans`, `mart_tenant_unit_economics`) must not slow down the gateway hot path (>35ms p95) or cause DuckDB single-writer lock failures under load.

Checking `SELECT spent FROM tenants` in Postgres before an LLM call suffers from classic check-then-act (TOCTOU) race conditions, and writing synchronously into DuckDB/BigQuery on the request path destroys latency and concurrency.

## Decision
1. **Payment-Grade Reserve → Execute → Reconcile (Redis Lua + Integer Micro-USD):**
   - Represent all money internally as exact integer **micro-USD** (`1 USD = 1_000_000`) — never `float`.
   - Before invoking an upstream LLM (or checking cache), execute a single atomic Redis Lua script combining **Sliding-Window RPM/TPM rate limiting** and **Budget Reservation**: estimate worst-case cost (`input_tokens * input_rate + max_tokens * output_rate`), verify `spent + reserved + est <= monthly_cap`, and reserve `est` with a 120s lease TTL.
   - Upon completion (including `try...finally` on SSE streaming disconnects or upstream failures), execute `budget_reconcile.lua` to release `est`, commit exact `actual_micro_usd` (which is `0` on cache hits or pre-billing errors), and return updated remaining budget.
2. **Hot-Path / Cold-Path Decoupling via Async Outbox:**
   - Gateway publishes a compact JSON `LedgerEvent` with a deterministic UUIDv7 `event_id` to **Redis Streams** (`XADD`, ~0.5ms) locally or **Cloud Pub/Sub** on GCP.
   - A separate `LedgerWorker` consumes in micro-batches (200 events or 1s), writes idempotently (`INSERT OR IGNORE` / `MERGE` on `event_id`) to DuckDB/BigQuery, and acknowledges the stream only after durable warehouse commit.

## Alternatives Considered

### Option A: Postgres `SELECT ... FOR UPDATE` Row Locking on Every Request
- **Pros:** Single datastore, strong ACID durability.
- **Cons:** Serializes all concurrent requests for a high-throughput tenant on a single row lock, creating severe lock contention and blowing the ≤35ms p95 budget under burst traffic.
- **Rejected:** Redis single-threaded Lua provides sub-millisecond atomic execution without database row-lock queues.

### Option B: Post-Request Asynchronous Spend Deduction (Eventual Budget Caps)
- **Pros:** Simplest implementation; zero pre-flight reservation logic.
- **Cons:** Allows runaway loops or concurrent bursts to overspend a tenant's hard cap by 10x before the async worker catches up.
- **Rejected:** Unacceptable for a sellable B2B FinOps control plane where hard cap enforcement is a core buyer requirement.

### Option C: Direct Synchronous Writes to DuckDB / BigQuery Streaming Insert API
- **Pros:** Zero worker infrastructure.
- **Cons:** DuckDB allows only one writer at a time (immediate lock crashes under concurrency); BigQuery streaming inserts add network latency and cost on the hot path.
- **Rejected:** Violates both concurrency stability and latency SLO.

## Consequences
- **Positive:** Zero budget overruns under 50x concurrency; zero float rounding drift; <2.5ms p95 budget+rate-limit check; zero warehouse lock contention on the hot path.
- **Positive:** At-least-once stream delivery + `event_id` deduplication yields effectively-once financial accounting even across worker crashes.
- **Trade-off:** Requires a lightweight background lease reaper (handling orphaned reservations if a gateway pod crashes mid-flight) and explicit `degraded_budget_mode` (`fail_closed` default vs opt-in `local_fallback`) if Redis is unreachable.
