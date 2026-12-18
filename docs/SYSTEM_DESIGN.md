# System Design: Aegis Token & Query FinOps Control Plane

> **Design References:** Grounded in distributed systems principles from `karanpratapsingh/system-design` (API Gateway, Caching, Circuit Breaker, Sliding-Window Rate Limiting, Idempotency, SLA/SLO/SLI) and capacity/latency calculations from `donnemartin/system-design-primer` (Latency Numbers, Powers of Two, Query Cache scaling).

---

## 1. High-Level Architecture (Hexagonal + Hot/Cold Path Split)

The control plane strictly separates the **Latency-Sensitive Hot Path** (API Gateway, Redis rate-limit/budget Lua, L1/L2 semantic cache, SQL AST/dry-run guard) from the **Throughput-Oriented Cold Path** (Async event stream, batched idempotent warehouse writer, dbt FinOps marts, Grafana dashboards).

```mermaid
flowchart TB
    subgraph Clients["Client Applications & Data Consumers"]
        App["AI Apps / Agents (OpenAI SDK)"]
        BI["Analysts / BI / CI SQL Jobs"]
        Admin["FinOps Lead / CTO (Admin API & Grafana)"]
    end

    subgraph HotPath["Control Plane Hot Path — FastAPI (Docker Local / Cloud Run GCP)"]
        Auth["Auth & Correlation Middleware\n(SHA-256 API Key, request_id)"]
        Idem["Idempotency Guard\n(Atomic Claim + Payload Hash)"]
        Budget["Budget & Sliding-Window RL\n(Redis Lua: Reserve-Execute-Reconcile)"]
        Cache["2-Tier Semantic Cache\nL1 Exact Redis + L2 pgvector HNSW\n+ FastEmbed ONNX + Entity Guard\n+ Single-Flight Coalescing"]
        Router["Complexity Scorer & Model Router\n+ Per-Provider Circuit Breaker"]
        SQLGuard["SQL Cost Interceptor\nsqlglot Sargability AST\n+ DuckDB EXPLAIN / BQ dry_run\n+ Safe Rewrite Suggester"]
    end

    subgraph StateStores["Operational State Stores"]
        Redis[("Redis 7 / Cloud Memorystore\nRate Limits, Budget Leases,\nL1 Cache, Single-Flight, Streams")]
        PG[("PostgreSQL 16 + pgvector\n/ Cloud SQL\nTenants, Keys, Pricing,\nTenant-Scoped HNSW Vectors")]
    end

    subgraph Upstreams["External Providers"]
        LLM_Fast["Fast/Cheap LLM Tier\n(Mock / Ollama / Gemini Flash)"]
        LLM_Frontier["Frontier LLM Tier\n(Mock / Gemini Pro / OpenAI)"]
        WH_Exec["Analytical Warehouse\n(DuckDB Local / BigQuery GCP)"]
    end

    subgraph ColdPath["Async Cold Path & Observability"]
        Stream["Event Outbox\n(Redis Streams / Cloud Pub/Sub)"]
        Worker["Batched Idempotent Ledger Worker"]
        dbt["dbt Core FinOps Marts\nfct_llm_spend, fct_warehouse_scans,\nmart_tenant_unit_economics"]
        OTel["OTel Collector -> Prometheus + Grafana\n/ GCP Cloud Trace & Monitoring"]
    end

    App --> Auth
    BI --> Auth
    Admin --> Auth
    Auth --> Idem
    Idem --> Budget
    Budget --> Cache
    Cache -- "L1 / L2 Hit ($0)" --> App
    Cache -- "Miss (Single-Flight Leader)" --> Router
    Router --> LLM_Fast
    Router --> LLM_Frontier
    Budget --> SQLGuard
    SQLGuard -- "dry_run / execute" --> WH_Exec

    Budget <--> Redis
    Cache <--> Redis
    Cache <--> PG
    Auth <--> PG
    Idem <--> PG

    Router -. "Async XADD / Publish" .-> Stream
    Cache -. "Async Hit Event" .-> Stream
    SQLGuard -. "Async SQL Event" .-> Stream
    Stream --> Worker
    Worker --> WH_Exec
    WH_Exec --> dbt
    HotPath -. "OTLP gen_ai.* Traces/Metrics" .-> OTel
    Admin --> OTel
```

---

## 2. Back-of-the-Envelope Capacity, Storage & Latency Math

Using baseline hardware/network latency figures from `system-design-primer` (same-datacenter RTT ≈ `0.5 ms`, 1 MB RAM read ≈ `0.25 ms`, 4 KB random SSD read ≈ `0.15 ms`, 2.5M seconds/month):

### 2.1 Target Reference Workload (Mid-Market Series B SaaS Tenant Base)
- **Traffic Volume:** `100 RPS` steady-state LLM requests (`~250M requests/month`), bursting to `500 RPS` peak + `20 RPS` SQL analyze/execute requests.
- **Tenant Scale:** 500 active tenants, 50,000 cached semantic entries per tenant average (bounded by TTL + LRU eviction), ~25M total vectors at full scale; local dev/benchmark targets 5,000–50,000 entries.

### 2.2 Gateway Hot-Path Latency Budget (Target: **p95 ≤ 35ms** Excluding Upstream LLM)

| Stage | Operation | Local / Same-AZ Target (p50) | p95 Budget | Notes |
|---|---|---|---|---|
| 1. Auth + Validation | SHA-256 hash + Redis-cached key lookup + Pydantic v2 | `0.8 ms` | `2.0 ms` | Key metadata cached 60s in Redis |
| 2. Rate Limit + Budget Reserve | Single pipelined Redis Lua script (RPM/TPM + micro-USD lease) | `0.8 ms` | `2.5 ms` | 1 network RTT (`0.5ms`) + Lua exec |
| 3. L1 Exact Cache Lookup | Redis `GET l1cache:{scope}:{prompt_sha256}` | `0.6 ms` | `1.5 ms` | **Short-circuits here at ~4ms total on exact hit!** |
| 4. Local Embedding (on L1 miss) | FastEmbed ONNX (`bge-small-en-v1.5`, 384-d) on CPU threadpool | `7.0 ms` | `13.0 ms` | Zero external network hop |
| 5. L2 Semantic Search (`pgvector`) | HNSW cosine search (`m=16, ef_search=40`) filtered by `tenant_id + scope` | `3.5 ms` | `8.5 ms` | Iterative index scan (pgvector ≥0.8) or partial scope filter |
| 6. Deterministic Entity/Slot Guard | Regex/token slot extraction + multiset equality | `0.4 ms` | `1.0 ms` | Pure Python CPU, zero I/O |
| 7. Complexity Scoring + Routing | Heuristic token/structure scorer + in-memory CB check | `0.3 ms` | `1.0 ms` | Pure CPU |
| 8. Async Ledger Publish | Fire-and-forget `XADD` (Redis Stream) / buffered queue | `0.5 ms` | `1.5 ms` | Off critical response path |
| **Total Overhead (L1 Hit)** | Stages 1 + 2 + 3 + 8 | **~2.7 ms** | **~7.5 ms** | Well under 35ms SLO |
| **Total Overhead (L2 Semantic Hit)** | Stages 1 + 2 + 3 + 4 + 5 + 6 + 8 | **~13.6 ms** | **~30.0 ms** | Within ≤35ms p95 SLO |
| **Total Overhead (Cache Miss Proxy)** | Stages 1..8 (excluding upstream LLM time) | **~13.9 ms** | **~31.0 ms** | Within ≤35ms p95 SLO |

### 2.3 Storage & Memory Sizing
- **Semantic Vector Row (`pgvector`):** `384 floats × 4 bytes = 1,536 bytes` vector + `~2 KB` prompt/response metadata + `~1 KB` HNSW graph overhead ≈ **`4.5 KB/entry`**.
  - 100,000 entries ≈ `450 MB` RAM (fits comfortably inside a 2 GB local Postgres container or small Cloud SQL instance).
  - 1,000,000 entries ≈ `4.5 GB` RAM (cleanly served by a standard 8–16 GB Cloud SQL/AlloyDB instance).
- **Redis Hot State:** Per-tenant sliding windows (`~256 B/tenant`) + active budget reservations (`~128 B/in-flight req`) + L1 exact cache (bounded `maxmemory-policy allkeys-lru`, 256 MB local / 1–4 GB Memorystore).
- **FinOps Ledger Events:** `~600 bytes/event` compressed Parquet/DuckDB/BigQuery ≈ `150 GB/year` at 250M requests/month (~ \$3/month in BigQuery active storage).

---

## 3. Critical Request Flows

### 3.1 LLM Gateway Hot Path (Reserve → Cache/Single-Flight → Route → Reconcile)

```mermaid
sequenceDiagram
    autonumber
    participant C as Client (OpenAI SDK)
    participant GW as FastAPI Gateway
    participant R as Redis (Lua + L1 + Lock)
    participant PG as Postgres (pgvector HNSW)
    participant LLM as Upstream LLM (Fast/Frontier)
    participant S as Event Stream (Redis/PubSub)

    C->>GW: POST /v1/chat/completions (Bearer key, optional Idempotency-Key)
    GW->>R: Lua: Check RPM/TPM sliding window + Reserve est_max_micro_usd
    alt Budget or Rate Limit Exceeded
        R-->>GW: REJECT (402 BUDGET_EXCEEDED or 429 RATE_LIMITED)
        GW-->>C: 402 / 429 Structured APIError + Retry-After
    else Reserved OK
        R-->>GW: OK (reservation_id, remaining_usd)
        GW->>R: GET L1 Exact Cache (tenant_id + scope + prompt_sha256)
        alt L1 Exact Hit
            R-->>GW: Cached completion
            GW->>R: Lua: Reconcile reservation (actual_cost = 0)
            GW--)S: Async Emit LLM_CACHE_HIT_L1 event
            GW-->>C: 200 OK (X-FinOps-Cache-Status: HIT_L1, Cost: $0)
        else L1 Miss & Cache Eligible
            GW->>GW: FastEmbed ONNX (384-d) in ThreadPool
            GW->>PG: HNSW cosine search WHERE tenant_id=$1 AND cache_scope_key=$2
            GW->>GW: Run Entity / Temporal / Numeric / Negation Guard
            alt L2 Semantic Hit (sim >= tau AND slots match)
                GW->>R: Lua: Reconcile reservation (actual_cost = 0)
                GW--)S: Async Emit LLM_CACHE_HIT_SEMANTIC event
                GW-->>C: 200 OK (X-FinOps-Cache-Status: HIT_SEMANTIC, Cost: $0)
            else L2 Miss -> Single-Flight Coalescing
                GW->>R: SET sf:{scope}:{prompt_hash} req_id NX PX 15000
                alt Follower (lock held by peer)
                    GW->>R: SUBSCRIBE sf:done:{key} (timeout 10s) -> read L1 cache
                else Leader (acquired lock)
                    GW->>GW: Score complexity -> select tier + check Circuit Breaker
                    GW->>LLM: Invoke Primary (fallback on 429/5xx/timeout)
                    LLM-->>GW: Response + Usage (input/cached/output/reasoning tokens)
                    GW->>GW: Compute exact actual_micro_usd via Pricing Catalog
                    GW->>R: Lua: Reconcile (release est, commit actual_micro_usd)
                    GW--)R: Async populate L1 + PUBLISH sf:done + DEL lock
                    GW--)PG: Async upsert L2 pgvector + slots
                    GW--)S: Async Emit LLM_UPSTREAM_CALL event
                    GW-->>C: 200 OK (X-FinOps-Cache-Status: MISS, X-FinOps-Cost-USD)
                end
            end
        end
    end
```

### 3.2 Warehouse SQL Cost Interceptor Flow

```mermaid
flowchart LR
    Q["SQL Query + Dialect\n(POST /v1/sql/analyze or /execute)"] --> Parse["1. sqlglot AST Parse\n(Reject syntax errors & DML/DDL)"]
    Parse --> Static["2. Static Policy Rules\n- Sargable CNF partition check\n- SELECT * wide table check\n- CROSS JOIN / Cartesian check\n- Alias & CTE table resolution"]
    Static --> Est["3. Warehouse Byte Estimation\nLocal: DuckDB Catalog + EXPLAIN\nGCP: BigQuery dry_run=True\n(+10 MiB min billing per table)"]
    Est --> Cost["4. USD Cost & Policy Verdict\nest_usd = ceil(bytes/TiB * $6.25)\nCompare vs tenant max_query_usd"]
    Cost -- "BLOCKED" --> Rewrite["5a. Generate Safe Rewrite Diff\n(Non-mutating suggestion)\nEmit SQL_BLOCKED ledger event\nReturn HTTP 403 / Verdict BLOCKED"]
    Cost -- "ALLOWED / WARN" --> Exec["5b. Execute (if /execute)\nEmit SQL_EXECUTED ledger event\nReturn rows + cost metadata"]
```

---

## 4. Distributed Systems Patterns & Consistency Model

### 4.1 CAP / PACELC Classification per Data Store
| Store | CAP / PACELC Profile | Why This Choice Fits |
|---|---|---|
| **PostgreSQL (`tenants`, `api_keys`, `idempotency_keys`)** | **CP / PC-EC** (Strong ACID) | API key revocations, tenant cap configs, and atomic idempotency unique constraints require strict linearizability. |
| **Redis (Rate Limits, Budget Leases, L1 Cache)** | **AP-leaning single-primary** with atomic Lua execution | Single-threaded Lua gives strong per-key atomicity at `<1ms`. Periodic snapshot + Postgres reconciliation handles durability. |
| **pgvector L2 Semantic Cache** | **Eventually consistent, best-effort** | Stale or missing cache entries only cause a safe fallback to the upstream LLM; cache writes happen asynchronously off the hot path. |
| **DuckDB / BigQuery FinOps Ledger** | **Eventual Consistency (At-Least-Once + Idempotent Merge)** | Sub-second eventual consistency (1–5s batch lag) decouples analytical locks from gateway latency while guaranteeing exact dollar totals via `event_id` deduplication. |

### 4.2 Sliding-Window Rate Limiter & Atomic Budget Lua Design
- **Sliding-Window Counter (per `karanpratapsingh/system-design`):** Stores current minute window count `C_curr` and previous minute window count `C_prev` with `EXPIRE 120s`. Effective rate = `C_curr + C_prev * (1 - elapsed_fraction_of_current_minute)`. Prevents fixed-window 2x boundary burst spikes at `O(1)` memory per tenant (unlike Sliding Log's unbounded sorted sets).
- **Atomic Reserve-Execute-Reconcile:** Implemented in two short Redis Lua scripts (`budget_reserve.lua` and `budget_reconcile.lua`) keyed by `budget:{tenant_id}:{YYYY-MM}`. Each reservation stores an expiry hash field; a lightweight reaper expires orphaned reservations if a worker crashes mid-request (bounded by 120s lease TTL).

### 4.3 Circuit Breaker State Machine (Upstream LLM & Cache)
Implemented per `(provider, model_tier)` and for `semantic_cache`:
- **CLOSED:** Requests flow normally. Track rolling window (30s) failure rate & consecutive timeouts/5xx/429s.
- **OPEN:** Trips when `consecutive_failures >= 5` OR (`requests >= 20` and `error_rate > 50%`). All calls fast-fail immediately (`0ms`) and route to configured fallback provider (or bypass cache if cache CB opens). Stays open for `cooldown_seconds = 30s`.
- **HALF-OPEN:** After cooldown, admits up to `3` probe requests. If all `3` succeed → transitions to **CLOSED**; any failure → immediately returns to **OPEN**.

### 4.4 Explicit Degraded Mode Matrix

| Failed Dependency | Impacted Path | Behavior | HTTP / Header Signal |
|---|---|---|---|
| **pgvector / Postgres slow or down** | Semantic cache L2 lookup | **Fail-Open:** Cache CB trips; skip L2, route to upstream LLM | `X-FinOps-Cache-Status: BYPASS_DEGRADED` |
| **FastEmbed threadpool saturated** | Embedding queue > max depth (64) | **Fail-Open:** Skip L2 embedding, route directly to upstream | `X-FinOps-Cache-Status: BYPASS_LOADSHED` |
| **Redis down** | Budget & Rate-Limit check | Default **`fail_closed`** (protects hard spend caps) OR opt-in **`local_fallback`** (in-memory 20% bucket) | `HTTP 503 SERVICE_UNAVAILABLE` (or `X-FinOps-Degraded: local_rl`) |
| **Primary LLM Provider 429/5xx** | Upstream inference | **Automatic Fallback:** Trip primary CB, invoke secondary tier/provider | `X-FinOps-Fallback-Used: true` |
| **Event Outbox (Redis Stream/PubSub) down** | Ledger telemetry emission | Buffer up to 1,000 events in memory ring buffer + emit structured fallback log line (`event=ledger_spillover`) so billing is recoverable and hot path never crashes | Counter `finops_ledger_spillover_total` increments |

---

## 5. Local \$0 to <30-Minute GCP Swap Architecture

No file in `src/finops/domain/` or `src/finops/services/` imports any cloud SDK. Switching environments requires only `CLOUD_PROVIDER=gcp` + Terraform deployment:

| Port (`src/finops/ports/`) | Local Adapter (`adapters/local/`) | GCP Adapter (`adapters/gcp/`) | Terraform Resource (`infra/terraform/gcp/`) |
|---|---|---|---|
| `LLMProvider` | `MockLLMProvider` / `OllamaLLMProvider` | `VertexAIGeminiProvider` | Vertex AI IAM binding (`roles/aiplatform.user`) |
| `EmbeddingProvider` | `FastEmbedLocalProvider` (ONNX CPU) | `FastEmbedLocalProvider` or `VertexEmbeddingProvider` | Same container / Vertex AI IAM |
| `SemanticCacheStore` | `PgVectorCacheStore` (Docker Postgres 16) | `PgVectorCacheStore` (Cloud SQL / AlloyDB via `DATABASE_URL`) | `google_sql_database_instance` + `pgvector` |
| `BudgetRateLimiter` | `RedisLuaBudgetLimiter` (Docker Redis 7) | `RedisLuaBudgetLimiter` (Cloud Memorystore via `REDIS_URL`) | `google_redis_instance` |
| `WarehouseClient` | `DuckDBWarehouseClient` (local `.duckdb` + catalog) | `BigQueryWarehouseClient` (`dry_run=True` + 10 MiB min) | `google_bigquery_dataset` + `google_bigquery_table` |
| `EventLedgerPublisher` | `RedisStreamLedgerPublisher` | `PubSubLedgerPublisher` | `google_pubsub_topic` + `google_pubsub_subscription` |
| `SecretVault` | `EnvSecretVault` | `GcpSecretManagerVault` | `google_secret_manager_secret` + IAM |

---

## 6. Security & STRIDE Threat Model Summary

| Threat | Vector | Concrete Mitigation |
|---|---|---|
| **Spoofing** | Forged or leaked tenant API keys | High-entropy keys (`fcp_live_<prefix>_<32B>`), SHA-256 hashed at rest, constant-time verify, key rotation + instant revocation endpoint |
| **Tampering** | SQL injection / DML via `/v1/sql/execute` | `sqlglot` AST allowlists read-only `SELECT`/`WITH` statements ONLY; rejects multi-statement payloads (`len(parsed) != 1`) and all DML/DDL |
| **Repudiation** | Tenant disputes monthly FinOps bill | Immutable append-only `raw_llm_events` / `raw_sql_events` with `event_id`, `request_id`, `prompt_sha256`, exact token counts, and `pricing_version` |
| **Information Disclosure** | Cross-tenant cache hit or PII in logs | Mandatory `tenant_id + cache_scope_key` partition filter; `LOG_PROMPT_CONTENT=false` by default; `gitleaks --redact` in CI |
| **Denial of Service** | Prompt flood, oversized payload, cache stampede | Max request body size (`256 KB`), sliding-window RPM/TPM limits, Redis single-flight coalescing, upstream timeouts & circuit breakers |
| **Elevation of Privilege** | Admin endpoints or SSRF to metadata IP `169.254.169.254` | Separate `ADMIN_API_KEY` scope for `/v1/admin/*`; strict server-side `ALLOWED_UPSTREAM_HOSTS` allowlist (no user-supplied base URLs) |
