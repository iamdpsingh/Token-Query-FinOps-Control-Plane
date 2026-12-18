# Observability, Telemetry & Production Runbooks

> **Methodology (per `observability-and-instrumentation`):** Every log, metric, and trace exists to answer a specific on-call or FinOps question. Instrumentation is written alongside every feature, never bolted on afterward.

---

## 1. On-Call & FinOps Questions (Driving Every Signal)

Before writing a single metric or log line, our telemetry MUST answer these five questions without reading source code:
1. **Latency:** Is the FinOps control plane adding >35ms p95 overhead, and if so, which hop (`redis_lua`, `fastembed`, `pgvector`, `sqlglot`) is slow?
2. **Money Protection:** Are any tenants hitting `402 BUDGET_EXCEEDED`, `429 RATE_LIMITED`, or experiencing ledger spillover?
3. **Cache & Router Effectiveness:** What is our live L1/L2 semantic cache hit rate, entity-guard rejection rate, and fast-vs-frontier routing ratio?
4. **Reliability:** Are any upstream LLM circuit breakers `OPEN`, or is the semantic cache running in `BYPASS_DEGRADED` mode?
5. **SQL Governance:** How many runaway SQL queries were blocked, what rules triggered most, and how much projected warehouse USD was prevented?

---

## 2. Signal Architecture

### 2.1 Structured JSON Logging (Why It Happened)
- Every log line is single-line JSON via `structlog` / Python JSON formatter.
- **Mandatory Fields on Every Line:** `timestamp`, `level`, `event` (stable snake_case name), `request_id`, `entry_point` (`http_gateway | http_sql | http_admin | ledger_worker | cli_eval | cli_benchmark`), `tenant_id` (safe in logs/traces, NEVER in metric labels).
- **Hard Privacy Rule:** NEVER log `Authorization` headers, API keys, raw `messages[]`, LLM completion text, or full SQL string literals containing PII. Log only `prompt_sha256` / `query_sha256`, token counts, micro-USD, and rule IDs.

```json
{
  "timestamp": "2026-12-18T18:10:02.412Z",
  "level": "info",
  "event": "llm_request_completed",
  "entry_point": "http_gateway",
  "request_id": "req_01JFK7Q8R9W2",
  "tenant_id": "acme-prod",
  "cache_status": "HIT_SEMANTIC",
  "route_tier": "cached",
  "routed_model": "gemini-2.0-flash",
  "cost_micro_usd": 0,
  "saved_micro_usd": 4200,
  "gateway_overhead_ms": 18.4
}
```

### 2.2 OpenTelemetry GenAI Traces (`gen_ai.*` Semantic Conventions)
Every `/v1/chat/completions` request emits a distributed trace exported via OTLP (`OTEL_EXPORTER_OTLP_ENDPOINT`):
- **Root Span:** `POST /v1/chat/completions`
- **Child Spans:** `finops.auth`, `finops.budget_reserve`, `finops.cache_l1`, `finops.embed_local`, `finops.cache_l2_pgvector`, `finops.entity_guard`, `chat <routed_model>`, `finops.budget_reconcile`, `finops.ledger_publish`.
- **Standard OTel GenAI Span Attributes (on `chat <routed_model>`):**
  - `gen_ai.operation.name = "chat"`
  - `gen_ai.provider.name` (`openai | gcp.vertex_ai | ollama | mock`)
  - `gen_ai.request.model`, `gen_ai.response.model`
  - `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`
  - `gen_ai.usage.cache_read.input_tokens`, `gen_ai.usage.reasoning.output_tokens`
  - `gen_ai.response.finish_reasons`
- **Custom FinOps Span Attributes:** `finops.cache.status`, `finops.cache.similarity`, `finops.cache.guard_rejected_reason`, `finops.cost.micro_usd`, `finops.saved.micro_usd`, `finops.fallback.used`.

### 2.3 Bounded-Cardinality RED & USE Metrics (Prometheus / OTel)
**Strict Cardinality Rule:** `tenant_id`, `request_id`, `api_key_id`, `prompt_sha256`, and raw SQL are **FORBIDDEN** as metric labels. Allowed label domains are small fixed enums:

| Metric Name | Type | Bounded Labels | Purpose |
|---|---|---|---|
| `http_server_request_duration_seconds` | Histogram | `method`, `route`, `status_class` | Endpoint RED latency (p50/p95/p99) |
| `finops_gateway_overhead_seconds` | Histogram | `cache_status`, `route_tier` | Control-plane overhead SLO (≤35ms p95) |
| `gen_ai_client_token_usage` | Histogram | `gen_ai_provider_name`, `gen_ai_request_model`, `gen_ai_token_type` | Standard OTel GenAI token distribution |
| `finops_llm_cost_usd_total` | Counter | `provider`, `routed_model`, `route_tier` | Cumulative actual LLM spend |
| `finops_llm_saved_usd_total` | Counter | `savings_source` (`cache_l1`, `cache_semantic`, `router`) | Cumulative dollar savings |
| `finops_cache_requests_total` | Counter | `outcome` (`hit_l1`, `hit_semantic`, `miss`, `guard_reject`, `bypass_policy`, `bypass_degraded`) | Cache hit rate & entity-guard rejection visibility |
| `finops_circuit_breaker_state` | Gauge | `dependency` (`cache_l2`, `llm_fast`, `llm_frontier`) | `0=closed`, `1=half_open`, `2=open` |
| `finops_sql_queries_total` | Counter | `dialect`, `verdict`, `primary_rule` | SQL interception rate by violation rule |
| `finops_sql_saved_usd_total` | Counter | `dialect` | Projected spend prevented by SQL blocks |
| `finops_ledger_outbox_lag` | Gauge | `backend` (`redis_stream`, `pubsub`) | USE saturation for cold-path ledger worker |
| `finops_ledger_spillover_total` | Counter | `reason` | Non-zero means outbox failed and spilled to logs |

---

## 3. SLOs, SLIs & Symptom-Based Alerts

Only two alert severities exist: **PAGE** (user-facing SLO breach, act immediately) and **TICKET** (degradation/drift, act within business day).

| Alert Name | Severity | Symptom Condition (PromQL) | Linked Runbook |
|---|---|---|---|
| `GatewayOverheadSLOBreach` | **PAGE** | `histogram_quantile(0.95, rate(finops_gateway_overhead_seconds_bucket[5m])) > 0.035` for 5m | [RB-001](#rb-001-gateway-overhead-slo-breach) |
| `GatewayHigh5xxRate` | **PAGE** | `sum(rate(http_server_request_duration_seconds_count{status_class="5xx"}[5m])) / sum(rate(http_server_request_duration_seconds_count[5m])) > 0.01` for 5m | [RB-002](#rb-002-high-5xx-error-rate-or-redis-outage) |
| `LedgerWorkerBacklogGrowing` | **TICKET** | `finops_ledger_outbox_lag > 10000` for 10m OR `increase(finops_ledger_spillover_total[5m]) > 0` | [RB-003](#rb-003-ledger-outbox-lag-or-spillover) |
| `SemanticCacheDegradedOrCBOpen` | **TICKET** | `finops_circuit_breaker_state{dependency="cache_l2"} == 2` for 5m | [RB-004](#rb-004-semantic-cache-circuit-breaker-open) |

---

## 4. Actionable Production Runbooks

### RB-001: Gateway Overhead SLO Breach
- **Means:** Control-plane p95 overhead exceeded 35ms (excluding upstream LLM). Usually caused by FastEmbed CPU saturation, `pgvector` HNSW index degradation, or Redis latency.
- **First Check:** Inspect OTel trace waterfall for slow `finops.*` child spans (`finops.embed_local` vs `finops.cache_l2_pgvector` vs `finops.budget_reserve`).
- **Mitigation:**
  1. If `finops.embed_local` > 20ms: verify `FASTEMBED_MAX_WORKERS` matches CPU cores and `FASTEMBED_QUEUE_LIMIT` is shedding load.
  2. If `finops.cache_l2_pgvector` > 15ms: check Postgres `EXPLAIN ANALYZE` to confirm HNSW index usage and reduce `hnsw.ef_search` from `40` to `24`.
- **Escalate To:** Platform / AI Infra on-call.

### RB-002: High 5xx Error Rate or Redis Outage
- **Means:** Either Redis is unreachable (triggering `503` for `fail_closed` tenants) or both primary & fallback upstream LLM providers are failing (`502`/`504`).
- **First Check:** Query `/readyz` and check `finops_circuit_breaker_state` + structured logs filtered by `level=error`.
- **Mitigation:**
  1. If Redis unreachable: check Redis / Cloud Memorystore health & connection pool exhaustion (`redis-cli info clients`). For critical tenants, temporarily switch `degraded_budget_mode` to `local_fallback` via Admin API if Postgres is healthy.
  2. If LLM upstreams failing: confirm fallback provider credentials and quota limits; verify circuit breaker transitions.
- **Escalate To:** Incident Commander / Cloud Infra on-call.

### RB-003: Ledger Outbox Lag or Spillover
- **Means:** `LedgerWorker` is falling behind Redis Streams / Pub/Sub, or DuckDB/BigQuery batch inserts are failing. Gateway hot path is still serving traffic, but FinOps dashboards are stale.
- **First Check:** Check `LedgerWorker` logs (`entry_point=ledger_worker`, `level=error`) and DuckDB lock / BigQuery quota status.
- **Mitigation:** Restart or scale worker consumer group (`XINFO GROUPS finops:ledger:events`). If spillover logs occurred, replay spilled JSON lines through `scripts/replay_spillover.py` (safe due to `event_id` idempotency).
- **Escalate To:** Data Platform on-call.

### RB-004: Semantic Cache Circuit Breaker Open
- **Means:** `pgvector` L2 cache tripped its circuit breaker; requests are safely failing open (`BYPASS_DEGRADED`) directly to upstream LLMs, increasing token spend until resolved.
- **First Check:** Check Postgres connectivity, connection pool saturation (`pg_stat_activity`), and disk/RAM pressure on the HNSW index.
- **Mitigation:** Resolve Postgres pressure or trigger expired-entry vacuum (`DELETE FROM semantic_cache_entries WHERE expires_at < NOW()`). Circuit breaker will auto-probe after 30s cooldown.
- **Escalate To:** Data / Platform on-call.
