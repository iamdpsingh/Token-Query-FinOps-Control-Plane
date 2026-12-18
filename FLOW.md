# FLOW.md — End-to-End User, Data, Failure & Engineering Flows

> **Purpose:** Single visual and operational reference mapping every end-to-end flow across **Aegis — Token & Query FinOps Control Plane (V1)**: operator onboarding, LLM hot-path governance, SQL cost interception, async FinOps analytics, failure recovery, and the AI-assisted GitHub PR delivery loop.

---

## 1. Customer & Operator Onboarding Flow (Business Journey)

```mermaid
flowchart LR
    Start["1. Deploy Stack\nLocal: make up ($0)\nGCP: terraform apply (<30m)"] --> Tenant["2. Provision Tenant\nPOST /v1/admin/tenants\n(monthly cap, RPM/TPM,\nmax SQL $, cache tau)"]
    Tenant --> Key["3. Mint Hashed API Key\nPOST /v1/admin/tenants/{id}/keys\n(fcp_live_... shown once,\nSHA-256 stored)"]
    Key --> Swap["4. Drop-In SDK Swap\nPoint OpenAI SDK base_url\n& BI/SQL client to Aegis"]
    Swap --> Live["5. Live Enforcement\nCache Hits ($0), Smart Routing,\nHard Caps, SQL Scan Blocks"]
    Live --> Review["6. Unit-Economics Review\nGrafana Dashboard &\nGET /v1/analytics/unit-economics"]
```

---

## 2. LLM Gateway Hot-Path Flow (Sync & SSE Streaming)

Target control-plane overhead: **p95 ≤ 35ms** (excluding upstream LLM inference).

```mermaid
flowchart TD
    Req["POST /v1/chat/completions\n(Bearer Key, Optional Idempotency-Key)"] --> Auth["1. Auth & Boundary Validation\nSHA-256 Key Verify (Redis 60s cache)\nPydantic v2 Schema Validation"]
    Auth -- "Invalid Key" --> E401["401 UNAUTHORIZED"]
    Auth --> Idem{"2. Idempotency-Key\nProvided?"}
    Idem -- "Reused w/ Different Body" --> E422["422 IDEMPOTENCY_KEY_REUSED"]
    Idem -- "In-Flight Duplicate" --> E409["409 IDEMPOTENCY_IN_FLIGHT"]
    Idem -- "Completed Replay" --> Replay["200 Replay Saved Response"]
    Idem -- "Claimed / None" --> RL["3. Atomic Redis Lua\nSliding-Window RPM/TPM Check\n+ Reserve est_max_micro_usd (120s lease)"]
    RL -- "Rate Exceeded" --> E429["429 RATE_LIMIT_EXCEEDED\n+ Retry-After"]
    RL -- "Cap Reached" --> E402["402 BUDGET_EXCEEDED"]
    RL -- "Reserved OK" --> Elig{"4. Cache Eligible?\ntemp<=0.3, no tools,\nno-cache unset"}
    Elig -- "No" --> Route["7. Complexity Scorer & Router\nSelect Fast vs Frontier Tier\n+ Check Provider Circuit Breaker"]
    Elig -- "Yes" --> L1{"5. L1 Exact Redis Cache\n(tenant_id + scope + prompt_sha256)"}
    L1 -- "HIT (~3ms)" --> Settle0["Reconcile actual_cost = $0\nEmit Async Ledger Event"]
    Settle0 --> RespHit["200 OK (JSON or SSE Replay)\nX-FinOps-Cache-Status: HIT_L1"]
    L1 -- "MISS" --> L2["6. Local FastEmbed ONNX (384-d)\n+ pgvector HNSW (tenant_id + scope)\n+ Entity/Temporal/Numeric/Negation Guard"]
    L2 -- "sim >= tau AND Slots Match" --> Settle0B["Reconcile actual_cost = $0\nEmit Async Ledger Event"]
    Settle0B --> RespSem["200 OK (JSON or SSE Replay)\nX-FinOps-Cache-Status: HIT_SEMANTIC"]
    L2 -- "MISS / Guard Reject" --> SF{"6b. Single-Flight Lock\nRedis SET NX (15s)"}
    SF -- "Follower" --> Wait["Await Pub/Sub sf:done (<=10s)\nRead Populated L1 Cache"]
    SF -- "Leader" --> Route
    Route --> Upstream["8. Invoke Upstream LLM (Sync or SSE)\nAutomatic Fallback on 429/5xx/Timeout"]
    Upstream --> Reconcile["9. try...finally Settlement\nExact Micro-USD via Pricing Catalog\nRedis Lua Reconcile (Release Lease + Commit)\nAsync L1/L2 Cache Put + Publish sf:done\nAsync Emit Ledger Event"]
    Reconcile --> RespMiss["200 OK + X-FinOps-* Headers"]
```

---

## 3. Warehouse SQL Cost Interception Flow

```mermaid
flowchart TD
    In["POST /v1/sql/analyze or /v1/sql/execute\n(sql, dialect, feature_tag)"] --> Parse["1. sqlglot Multi-Dialect Parse\nReject syntax errors & multi-statement SQL"]
    Parse --> RO{"2. Read-Only\nSELECT / WITH?"}
    RO -- "DML / DDL Detected" --> Block["Verdict: BLOCKED\nHTTP 403 SQL_POLICY_BLOCKED\nEmit SQL_BLOCKED Ledger Event"]
    RO -- "Yes" --> AST["3. Static AST Policy Engine\n- Resolve CTEs, subqueries & aliases\n- Enforce sargable CNF partition filter\n  (reject DATE(col), CAST(col), OR traps)\n- Check SELECT * wide tables & CROSS JOIN"]
    AST --> DryRun["4. Warehouse Byte Estimation\nLocal: DuckDB Catalog + EXPLAIN\nGCP: BigQuery dry_run=True\n(+10 MiB min billing per table)"]
    DryRun --> Budget{"5. Policy & Cost Check\nZero BLOCK rules AND\nest_usd <= tenant max_sql_query_usd?"}
    Budget -- "No" --> Rewrite["Generate Non-Mutating Safe Rewrite Diff\n(Validated via sqlglot parse)"] --> Block
    Budget -- "Yes" --> Mode{"Endpoint Mode?"}
    Mode -- "/analyze" --> OutA["200 OK (Verdict: ALLOWED / WARN\nBytes + USD + Warnings)"]
    Mode -- "/execute" --> Exec["Execute Read-Only Query (max 1000 rows)\nEmit SQL_EXECUTED Ledger Event\n200 OK + Rows + Cost Metadata"]
```

---

## 4. Cold-Path FinOps Ledger & dbt Unit-Economics Flow

```mermaid
flowchart LR
    GW["Gateway & SQL Guard\n(Hot Path <= 1.5ms XADD)"] -. "JSON LedgerEvent\n(UUIDv7 event_id)" .-> Outbox["Async Event Outbox\nLocal: Redis Streams\nGCP: Cloud Pub/Sub"]
    Outbox --> Worker["LedgerWorker\nMicro-Batch (200 events / 1s)\nConsumer Group + XACK after commit"]
    Worker -- "Idempotent MERGE / INSERT OR IGNORE\n(deduped on event_id)" --> Raw["Raw Warehouse Tables\nraw_llm_events\nraw_sql_events\n(DuckDB Local / BigQuery GCP)"]
    Raw --> DBT["dbt Core Models + Tests\nfct_llm_spend\nfct_warehouse_scans\nmart_tenant_unit_economics"]
    DBT --> API["GET /v1/analytics/unit-economics"]
    DBT --> Dash["Grafana FinOps Dashboard\n(Styled per DESIGN.md)"]
```

---

## 5. Failure & Degraded-Mode Recovery Flows

| Failure Event | Immediate Hot-Path Reaction | Billing / Safety Outcome | Recovery Trigger |
|---|---|---|---|
| **Postgres / `pgvector` down** | Cache Circuit Breaker opens (`30s` cooldown); skip L2 cache (`X-FinOps-Cache-Status: BYPASS_DEGRADED`) | Safe fail-open; requests still succeed via upstream LLM | Auto Half-Open probe after `30s` (3 consecutive passes → Closed) |
| **FastEmbed CPU queue full (>64)** | Shed embedding load immediately (`X-FinOps-Cache-Status: BYPASS_LOADSHED`) | Protects ≤35ms p95 latency SLO | Immediate recovery once queue depth drops |
| **Redis unreachable** | Default `fail_closed` → `503 CONTROL_PLANE_UNAVAILABLE`; opt-in `local_fallback` → in-memory 20% token bucket | Zero uncapped budget leak on strict tenants | Automatic resume when Redis health check passes |
| **Primary LLM returns 429/5xx/timeout** | Trip primary provider CB after 5 failures; route to configured fallback model (`X-FinOps-Fallback-Used: true`) | Zero dropped user requests; settled at fallback pricing | Auto Half-Open probe after `30s` |
| **SSE client disconnects mid-stream** | `try...finally` settles accumulated output tokens via fallback token estimator and releases lease | Zero leaked Redis budget reservations | Immediate per-request settlement |
| **Outbox (Redis Streams/PubSub) down** | Buffer up to 1,000 events in memory ring buffer; overflow emits structured `event=ledger_spillover` JSON log | Hot path stays online; replay script recovers exact dollars idempotently | Replay via `scripts/replay_spillover.py` |

---

## 6. AI Agent & Engineering Delivery Workflow (GitHub PR Cadence)

Every engineering task in [tasks/todo.md](./tasks/todo.md) follows this tight, verifiable loop:

```mermaid
flowchart LR
    S0["1. Load Focused Context\nAGENTS.md + CONSTRAINTS.md\n+ SPEC section + 1 Task"] --> S1["2. Branch From main\nfeat/* | fix/* | docs/*"]
    S1 --> S2["3. TDD Red-Green\nWrite Failing Test First\nImplement Minimal Fix"]
    S2 --> S3["4. Fast Local Gate\nmake check-fast (<5s)\nmake test (<90s)"]
    S3 --> S4["5. Small Atomic Commits\nConventional Commits\n(~50-300 lines each)"]
    S4 --> S5["6. Open Focused PR\ngh pr create\nCI Runs make check-full"]
    S5 --> S6["7. Merge & Clean Up\ngh pr merge --merge --delete-branch\nUpdate tasks/todo.md"]
```
