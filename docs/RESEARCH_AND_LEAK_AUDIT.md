# Research & Production Leak Audit: Token & Query FinOps Control Plane

> **Purpose:** Transform the high-level Project 1 blueprint into a **commercially sellable, production-hardened B2B product** by benchmarking the 2025–2026 competitive landscape and systematically identifying and closing **12 hidden engineering leaks** that break naive LLM/FinOps gateways in production.

---

## 1. Market & Competitive Landscape (2025–2026)

### Who Buys This & Why Now
Series A–C B2B AI SaaS companies and enterprise data teams face an acute **Gross Margin Compression** problem:
- Traditional SaaS enjoys 75–85% gross margins. AI SaaS drops to **45–65%** because every user session burns both **LLM inference tokens** and **analytical warehouse scan bytes** (e.g., BigQuery on-demand at **\$6.25/TiB** for RAG analytics, agent SQL tools, and internal BI).
- CFOs and VPs of Engineering cannot answer a basic question: *"What is our true combined AI + warehouse COGS per tenant/customer, and how do we enforce hard unit-economics guardrails before a runaway loop or unpartitioned SQL query burns \$10,000 over a weekend?"*

### Competitive Positioning Matrix

| Product | Strengths | Critical Gaps (Where Aegis Wins) |
|---|---|---|
| **LiteLLM** (OSS Python Proxy) | High community adoption, virtual keys, hard budgets, 100+ model adapters, provider prompt-caching passthrough | Weak turnkey semantic caching (no built-in entity/temporal collision guard); **zero** data warehouse SQL cost interception; no unified dbt unit-economics mart; Python proxy hot-path overhead spikes under high concurrency without careful tuning |
| **Portkey** (Enterprise SaaS / Palo Alto Networks ecosystem) | Mature 4-tier org/workspace/project/user budget hierarchy, turnkey semantic caching, compliance governance | Proprietary SaaS vendor lock-in & seat/volume pricing; **zero** warehouse SQL cost governance; no local \$0 self-contained dbt unit-economics ledger |
| **Helicone** | Strong prompt/session observability dashboards and cost visibility | Historically observability-first rather than active hard-cap enforcement; slower open-source gateway momentum; **zero** warehouse SQL governance |
| **SELECT / Chaos Genius / BigQuery FinOps Tools** | Deep Snowflake/BigQuery warehouse cost visibility & recommendations | **Zero** LLM gateway, semantic caching, or AI token routing; siloed from product COGS |
| **Aegis (This Product)** | **Unified Token + Warehouse SQL FinOps Control Plane**, tenant-isolated entity-guarded semantic cache, atomic Reserve-Execute-Reconcile budgets, sargable `sqlglot` + BigQuery `dry_run` guard, dbt `mart_tenant_unit_economics`, 100% local \$0 Docker Compose ↔ <30-min GCP Terraform portability | Explicitly scoped V1 (focuses on OpenAI/Vertex + DuckDB/BigQuery first; Snowflake/SSO deferred to V2) |

### Commercial ROI Math (Buyer Pitch)
Consider a typical Series B AI SaaS startup spending **\$40,000/mo on LLMs + \$15,000/mo on BigQuery (\$55,000/mo total)**:
- **Tenant-isolated semantic caching (25–35% hit rate on repetitive support/copilot queries):** saves ~\$10,000–\$14,000/mo.
- **Complexity-based tier routing (moving 40% of simple extraction/classification off frontier models to 10x cheaper fast models):** saves ~\$9,000–\$12,000/mo.
- **SQL Cost Guard (blocking unpartitioned full-table scans & `SELECT *` before BigQuery executes):** cuts 25–40% of ad-hoc/BI waste (~ \$3,750–\$6,000/mo).
- **Combined conservative savings:** **\$22,750–\$32,000/mo (41–58% total spend reduction)** with zero vendor lock-in and <35ms p95 overhead.

---

## 2. The 12-Leak Production Gap Audit

The initial blueprint outlines the five core components cleanly, but **a naive implementation of those five components will leak money, tenant data, or latency in real production**. Below are the 12 exact leaks uncovered during Principal-level design review and how our V1 architecture permanently seals every one of them.

---

### Leak 1: Cross-Tenant Semantic Cache Breach (Severity: CRITICAL / Security)
- **Failure Scenario:** Tenant A asks `"Summarize our Q3 enterprise churn drivers"` using Tenant A's proprietary system prompt or RAG context. A global `pgvector` table matches Tenant B's similar prompt and serves Tenant A's confidential answer to Tenant B.
- **Root Cause:** Indexing embeddings in a flat global vector table without mandatory multi-tenant isolation keys.
- **Engineering Fix:**
  - Every `semantic_cache_entries` row and L1 Redis key MUST include a composite isolation partition key:
    `cache_scope_key = sha256(tenant_id || system_prompt_hash || model_policy_id || tools_hash || response_format_hash || temperature_bucket)`
  - Every `pgvector` SQL lookup MUST filter `WHERE tenant_id = $1 AND cache_scope_key = $2 AND expires_at > NOW()`.
  - Tenants can opt out per-request via header `X-FinOps-Cache-Control: no-cache` or `no-store`.
- **Verification:** Mandatory CI canary test in `evals/run_cache_eval.py` asserting **0.0% cross-tenant hits** across identical prompts sent by Tenant A and Tenant B.

---

### Leak 2: Semantic Cache False Positives on Entities, Time, Numbers & Negations (Severity: HIGH / Correctness)
- **Failure Scenario:** `"Summarize Q3 2026 revenue"` vs `"Summarize Q4 2026 revenue"`, `"Refund policy for orders under $50"` vs `"under $500"`, or `"Should we enable feature X?"` vs `"Should we NOT enable feature X?"` routinely score `0.95–0.98` cosine similarity on dense sentence embeddings and collide disastrously.
- **Root Cause:** Bi-encoder embeddings compress high-level topic semantics while smoothing over critical single-token modifiers (dates, quarters, numbers, currency values, proper IDs, negation polarity).
- **Engineering Fix:** Two-stage **Vector Recall + Deterministic Slot-Guard Verification**:
  1. Stage 1 retrieves top-`k=3` candidates above cosine similarity threshold `τ` (default `0.93`, calibrated via eval sweep).
  2. Stage 2 extracts deterministic slot sets from both incoming prompt and candidate prompt:
     - **Temporal tokens:** quarters (`Q1–Q4`), years (`20xx`), months, ISO dates, relative windows (`last 7 days` vs `last 30 days`).
     - **Numeric & Currency tokens:** numbers, percentages, dollar/euro amounts (`$50` vs `$500`).
     - **Identifiers & Codes:** UUIDs, ticket/order IDs (`ORD-123`), emails, quoted literals, snake/camel identifiers.
     - **Negation Polarity:** presence/count of negation markers (`not`, `never`, `without`, `exclude`, `don't`, `except`).
  3. A candidate is accepted **only if** similarity ≥ `τ` **AND** all extracted slot multisets match exactly. Any mismatch forces a safe cache miss.
- **Verification:** 500-prompt golden eval suite with dedicated adversarial buckets proving **≤1.5% false-positive rate**.

---

### Leak 3: Non-Deterministic & Tool-Calling Prompts Poisoning the Semantic Cache (Severity: HIGH / Correctness)
- **Failure Scenario:** An agentic prompt with `temperature=0.9`, `tools=[...]`, or multi-turn conversation history (`messages` length > 2) gets cached and returns stale or wrong tool arguments.
- **Root Cause:** Treating all `/v1/chat/completions` calls as deterministic single-turn QA.
- **Engineering Fix:**
  - **Cache Eligibility Policy:** By default, semantic caching applies ONLY when `temperature <= 0.3`, `n == 1`, `tools` is absent (or `tool_choice == "none"`), and `X-FinOps-Cache-Control != "no-cache"`.
  - Multi-turn conversations compute `conversation_prefix_hash = sha256(messages[:-1])` and embed only the final user turn while partitioning strictly on `conversation_prefix_hash`, so follow-ups in different threads never collide.
- **Verification:** Unit + contract tests verifying automatic cache bypass for high-temperature, tool-calling, and divergent multi-turn requests.

---

### Leak 4: External Embedding API Latency Blowing the 35ms Gateway Budget (Severity: HIGH / Performance)
- **Failure Scenario:** Calling OpenAI/Vertex embedding APIs synchronously on every request adds 120–250ms p95 latency and incurs embedding API fees, violating the <35ms p95 gateway overhead budget.
- **Root Cause:** Network round-trip to a remote inference endpoint inside the cache-lookup hot path.
- **Engineering Fix:**
  - Check **L1 Redis Exact Hash** first (`sha256(normalized_prompt + cache_scope_key)` → ~0.5–1.5ms, zero embedding needed!).
  - On L1 miss, compute 384-dimensional embeddings **in-process locally** via **FastEmbed ONNX quantized `BAAI/bge-small-en-v1.5`** inside a bounded `ThreadPoolExecutor` (~6–12ms CPU), then query `pgvector` HNSW (~4–8ms).
  - Total cache-lookup overhead stays ~15–26ms p95 — comfortably under the 35ms SLO.
- **Verification:** 5,000-request replay benchmark measuring exact p50/p95/p99 latency breakdown per stage (`auth`, `rate_limit`, `l1_cache`, `embed`, `pgvector`, `guard`, `route`).

---

### Leak 5: Distributed Budget Overrun Under Concurrent Requests (Severity: CRITICAL / Financial)
- **Failure Scenario:** Tenant has \$1.00 left in monthly cap. 20 concurrent requests arrive simultaneously, each checks `spent_usd < cap_usd` in Postgres, all 20 pass, and all 20 call GPT-4/Gemini Pro—burning \$4.00 and blowing the hard cap by 4x.
- **Root Cause:** Classic check-then-act (TOCTOU) race condition without atomic reservation.
- **Engineering Fix:** Payment-grade **Reserve → Execute → Reconcile** pattern via atomic **Redis Lua scripts** (with Postgres as durable backing store):
  1. **Reserve (Pre-Flight):** Estimate worst-case cost in micro-USD (`input_tokens * input_rate + max_tokens * output_rate`). Atomic Lua checks `spent + in_flight_reserved + est <= cap`. If yes, increments `in_flight_reserved` and sets a per-reservation lease TTL (e.g., 120s) to guard against worker crashes. If no, returns `HTTP 402 Payment Required` (`BUDGET_EXCEEDED`) immediately.
  2. **Execute:** Upstream LLM call runs (sync or streaming).
  3. **Reconcile (Post-Flight):** Atomic Lua decrements `in_flight_reserved` by `est`, increments `spent` by exact `actual_cost_micro_usd`, and emits an idempotent ledger event. If upstream fails before billing, `actual_cost = 0` and reservation is released cleanly.
- **Verification:** Integration test firing 50 concurrent requests against a \$0.05 remaining budget asserting `total_settled_spend <= $0.05` and zero negative balances.

---

### Leak 6: SSE Streaming (`stream: true`) Breaking Token Accounting & Caching (Severity: HIGH / Parity)
- **Failure Scenario:** Production AI apps overwhelmingly use `stream: true`. Naive gateways either fail on SSE, fail to capture token usage when clients disconnect mid-stream, or fail to populate the semantic cache from streamed deltas.
- **Root Cause:** OpenAI/Vertex SSE streams emit `usage` only in the final chunk (requiring `stream_options: {"include_usage": true}` on OpenAI-compatible backends), and client disconnects abort the generator before final accounting.
- **Engineering Fix:**
  - Automatically inject `stream_options.include_usage = true` for OpenAI-compatible upstreams.
  - Wrap the `StreamingResponse` async generator in a `try ... finally` accumulator that collects content deltas and final usage; if the client disconnects early before the final usage chunk arrives, fall back to deterministic `tiktoken`/character-ratio token estimation on accumulated output chunks so **reconciliation and billing ALWAYS settle accurately** in `finally`.
  - On complete stream (`finish_reason == "stop"`), asynchronously populate L1/L2 semantic cache via background task without delaying final `[DONE]` SSE flush.
- **Verification:** Contract tests covering full SSE stream, mid-stream client disconnect, and cache-hit streamed replay (`X-FinOps-Cache-Status: HIT_SEMANTIC`).

---

### Leak 7: Model Pricing Drift (Cached Input Tokens, Reasoning Tokens & Float Rounding) (Severity: MEDIUM-HIGH / Financial)
- **Failure Scenario:** Providers charge different rates for `input_tokens`, `cached_input_tokens` (50–90% cheaper), `output_tokens`, and `reasoning_tokens` (thinking models), and change prices periodically. Naive single-rate pricing misreports unit economics by 2–5x, and IEEE-754 `float` accumulates rounding errors across millions of rows.
- **Root Cause:** Flat `in/out` price dict and floating-point arithmetic.
- **Engineering Fix:**
  - Versioned, effective-dated `model_pricing_catalog` (`model_id`, `provider`, `effective_from`, `input_micro_usd_per_1m`, `cached_input_micro_usd_per_1m`, `output_micro_usd_per_1m`, `reasoning_micro_usd_per_1m`).
  - All math uses exact integer **micro-USD** (`1 USD = 1,000,000 micro-USD`) with `Decimal` ceiling/half-up rounding at settlement.
- **Verification:** Unit tests verifying exact micro-USD calculations across standard, prompt-cached, reasoning, and zero-cost cache-hit responses.

---

### Leak 8: Naive `sqlglot` Partition Checks Missing Non-Sargable Predicates & BigQuery 10 MiB Minimum Billing (Severity: HIGH / Data FinOps)
- **Failure Scenario:** An analyst writes `SELECT * FROM fact_events WHERE DATE(event_ts) = '2026-12-01'` or `WHERE event_date >= '2026-12-01' OR country = 'US'`. A naive AST check that merely looks for `event_date` inside `WHERE` passes it — yet BigQuery **disables partition pruning** and scans the entire 4 TB table (\$25 burned!). Conversely, querying a tiny 200 KB table in BigQuery still bills a **10 MiB minimum per table referenced**.
- **Root Cause:** Confusing column mention with a **sargable conjunctive pruning predicate**, and ignoring cloud warehouse billing minimums.
- **Engineering Fix:**
  - Implement a proper **Sargability & Conjunctive Normal Form (CNF) Analyzer** on the `sqlglot` AST:
    1. Reject non-read-only statements (DML/DDL: `DROP`, `DELETE`, `UPDATE`, `INSERT`, `MERGE`, `TRUNCATE`) in analytical endpoints.
    2. Walk every referenced table (including inside CTEs and subqueries, resolving aliases properly).
    3. For any table marked `partition_col` in the catalog, verify a **top-level conjunctive (`AND`-connected)** comparison predicate (`=`, `>`, `>=`, `<`, `<=`, `BETWEEN`, `IN`) directly on the bare partition column (NOT wrapped in a function like `DATE(col)` or `CAST(col)`, NOT inside an `OR` branch without a matching partition filter on both sides, NOT `IS NOT NULL` or `!=`).
    4. Flag `SELECT *` on tables exceeding configurable column threshold (default >10 columns) or wide byte width, and flag `CROSS JOIN` / comma-join without join condition.
  - **Cost Estimation:**
    - Local (`DuckDBWarehouseClient`): reads table row/column byte statistics from DuckDB catalog + `EXPLAIN (FORMAT JSON)` to compute realistic projected bytes scanned with pruning factor.
    - GCP (`BigQueryWarehouseClient`): calls `dry_run=True, use_query_cache=False`, reads `total_bytes_processed`, enforces BigQuery's **10 MiB (`10 * 1024 * 1024` bytes) minimum billable per non-zero table scan**, and computes cost at configurable on-demand rate (default **\$6.25/TiB**).
  - **Safe Rewrite Suggester:** Returns a deterministic, human-reviewable SQL rewrite suggestion (e.g., replacing `DATE(event_ts) = '2026-12-01'` with `event_ts >= '2026-12-01 00:00:00' AND event_ts < '2026-12-02 00:00:00'`, adding partition predicate placeholder, or projecting top columns) — **never silently mutating and executing user SQL**.
- **Verification:** 100-query adversarial SQL eval suite covering CTEs, aliases, `OR` traps, function-wrapped predicates, `CROSS JOIN`, `SELECT *`, and valid pruned queries.

---

### Leak 9: Hot-Path Warehouse Write Contention (DuckDB Single-Writer Lock & BigQuery Latency) (Severity: HIGH / Scalability)
- **Failure Scenario:** Writing cost events synchronously into DuckDB during `/v1/chat/completions` causes immediate write-lock contention under 20+ concurrent requests and adds 50–300ms latency.
- **Root Cause:** Coupling OLTP/gateway hot path to an OLAP analytical store.
- **Engineering Fix:** **Strict Hot-Path / Cold-Path Decoupling (Async Outbox)**:
  - Gateway appends a compact JSON ledger event (with deterministic UUID `event_id`) to **Redis Streams** (`XADD finops:ledger:events`) locally (~0.5ms) or **GCP Cloud Pub/Sub** on GCP.
  - A dedicated background `LedgerWorker` consumes events in micro-batches (e.g., 200 events or every 1 second), deduplicates on `event_id` (`INSERT OR IGNORE` / `MERGE`), and flushes to DuckDB / BigQuery.
  - Redis Streams consumer groups (`XREADGROUP` + `XACK`) guarantee at-least-once delivery; `event_id` deduplication yields **effectively-once** accounting.
- **Verification:** Integration test killing/restarting the worker mid-batch and replaying messages, proving 0 lost events and 0 double-counted rows.

---

### Leak 10: Control-Plane Dependency Outage Behavior (Undefined Fail-Open vs Fail-Closed) (Severity: HIGH / Reliability)
- **Failure Scenario:** Redis or `pgvector` has a 10-second hiccup. Without explicit degraded-mode policies, either the entire AI app goes down unnecessarily (bad for cache outage) OR tenants bypass hard budget limits silently (bad for FinOps guarantees).
- **Root Cause:** Missing circuit breakers and undifferentiated error handling across optional vs mandatory control-plane components.
- **Engineering Fix:** Explicit **Degraded Mode Matrix**:
  - **Semantic Cache (`pgvector` / FastEmbed) outage:** ALWAYS **fail-open** (trip cache circuit breaker for 30s, bypass cache, route directly to upstream LLM, emit `X-FinOps-Cache-Status: BYPASS_DEGRADED` + alert metric).
  - **Hard Budget / Rate-Limit (Redis) outage:** Configurable per tenant (`degraded_budget_mode`):
    - Default **`fail_closed` (`HTTP 503`)** for strict hard-cap tenants so zero uncapped spend leaks.
    - Opt-in **`local_fallback`** (in-memory conservative token bucket at 20% of rate limit) for mission-critical prod tenants that prefer availability over tight caps.
  - **Upstream LLM provider 429/5xx/timeout:** Per-provider **Circuit Breaker** (Closed → Open after 5 failures in 30s → Half-Open after 30s probe) automatically failing over to configured secondary provider/model.
- **Verification:** Fault-injection unit + integration tests simulating Redis down, Postgres down, and primary LLM 429/503 outage.

---

### Leak 11: Security, API Key Exposure, PII in Telemetry & SSRF (Severity: CRITICAL / Security)
- **Failure Scenario:** Plaintext tenant API keys stored in Postgres get dumped in a breach; raw customer prompts (containing PII/secrets) land in Prometheus labels, JSON logs, or Grafana dashboards; custom upstream URLs allow SSRF against GCP metadata endpoint (`169.254.169.254`).
- **Root Cause:** Missing security-by-design at control-plane boundaries.
- **Engineering Fix:**
  - **API Keys:** Format `fcp_live_<8-char-prefix>_<32-byte-random>`. Store ONLY `key_prefix` + `sha256(full_key)` (with constant-time comparison `hmac.compare_digest`). Never log full keys.
  - **Zero-PII Telemetry:** Never log raw `messages` or completion text by default (`LOG_PROMPT_CONTENT=false` hardcoded off in production). Store only `prompt_sha256`, token counts, cost, and latency.
  - **Bounded Metric Cardinality:** NEVER put `tenant_id`, `api_key_id`, `request_id`, or raw SQL in Prometheus/OTel metric labels — use bounded labels (`provider`, `model`, `cache_status`, `route_tier`, `status_class`, `sql_verdict`) and keep high-cardinality IDs in structured JSON logs and traces only.
  - **SSRF Protection:** Upstream provider endpoints come exclusively from server-side allowlisted configuration (`ALLOWED_UPSTREAM_HOSTS`), never from user request headers/bodies.
- **Verification:** Security unit tests + Semgrep + Gitleaks CI gates + log inspection test asserting zero raw prompts/keys in captured logs.

---

### Leak 12: Idempotency Key TOCTOU & Cache Stampede (Thundering Herd) (Severity: MEDIUM-HIGH / Reliability & Cost)
- **Failure Scenario:** (a) A client retries a timed-out `POST /v1/chat/completions` with the same `Idempotency-Key` and gets double-billed; (b) 50 users ask the exact same uncached breaking-news question in the same 500ms window, triggering 50 duplicate frontier LLM calls.
- **Root Cause:** Non-atomic idempotency checks and missing single-flight request coalescing.
- **Engineering Fix:**
  - **Idempotency Keys:** Optional `Idempotency-Key` header claimed atomically via Postgres `UNIQUE (tenant_id, idempotency_key)` (or Redis `SET NX`) with `request_body_sha256`. Reusing the same key with a different payload returns `HTTP 422 IDEMPOTENCY_KEY_REUSED`; in-flight duplicate returns `HTTP 409 CONFLICT` (per `api-and-interface-design`).
  - **Single-Flight Coalescing (Anti-Stampede):** On an L1/L2 cache miss for a cache-eligible prompt, acquire a short-lived Redis lease `SET sf:{cache_scope_key}:{prompt_hash} {req_id} NX PX 15000`. The leader calls the upstream LLM, writes the cache, and publishes a Redis Pub/Sub completion signal (`PUBLISH sf:done:{key} ok`). Concurrent followers await the signal (bounded timeout, e.g., 10s) and serve directly from L1 cache — collapsing 50 concurrent identical requests into **1 upstream LLM call**.
- **Verification:** Integration stampede test firing 50 concurrent identical prompts asserting `upstream_call_count == 1`, plus idempotency replay/conflict contract tests.

---

## 3. Summary: From Basic Blueprint to Sellable Product

| Blueprint Gap | Commercial Impact If Unfixed | Sealed In Module |
|---|---|---|
| Global semantic cache | Catastrophic cross-tenant data leak | `semantic-cache` |
| Raw cosine similarity only | Wrong financial/date answers served from cache | `semantic-cache` |
| External embeddings on hot path | >150ms proxy latency (unusable) | `semantic-cache` |
| Non-atomic budget check | Concurrent traffic blows hard monthly cap | `budget-and-ratelimit` |
| Missing SSE streaming accounting | Broken for 80% of real AI apps | `llm-gateway` |
| Naive SQL column check | Function-wrapped & `OR` queries scan TBs anyway | `sql-cost-guard` |
| Synchronous DuckDB ledger writes | Write lock crashes gateway under load | `finops-ledger-and-obs` |
| Plaintext keys / prompt logs | Fails SOC2 & B2B security review | `budget-and-ratelimit`, `telemetry` |
| Flat float pricing | Wrong unit economics & drift on cached/reasoning tokens | `core-contracts` |
| Undefined Redis/DB outage behavior | Unexpected downtime or uncapped spend | `budget-and-ratelimit`, `llm-gateway` |
