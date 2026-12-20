# API, Port & Data Contracts

> **Principle (per `api-and-interface-design`):** Contract first. Every public HTTP endpoint, Hexagonal Python `Protocol`, database table, and ledger event schema is frozen here before implementation begins. All changes are additive and backward compatible.

---

## 1. Unified Error Envelope & HTTP Status Mapping

Every non-2xx response across all endpoints returns this exact JSON envelope (never raw stack traces or inconsistent shapes):

```json
{
  "error": {
    "code": "BUDGET_EXCEEDED",
    "message": "Monthly budget cap of $500.00 reached for tenant 'acme-prod'.",
    "request_id": "req_01JFK7Q8R9W2X4Y6Z8A1B3C5D7",
    "details": {
      "tenant_id": "acme-prod",
      "monthly_cap_usd": "500.000000",
      "spent_usd": "499.982100",
      "reserved_usd": "0.020000"
    }
  }
}
```

| HTTP Status | Machine `code` | Meaning | Retryable? |
|---|---|---|---|
| `400` | `INVALID_REQUEST` | Malformed JSON, unsupported SQL syntax, multi-statement SQL | No |
| `401` | `UNAUTHORIZED` | Missing, invalid, or revoked API key | No |
| `402` | `BUDGET_EXCEEDED` | Tenant hard monthly USD spend cap reached | No (until cap raised / next month) |
| `403` | `SQL_POLICY_BLOCKED` / `FORBIDDEN` | SQL query violated FinOps cost/safety policy or insufficient role | No (modify query) |
| `404` | `NOT_FOUND` | Unknown tenant, key, or resource | No |
| `409` | `IDEMPOTENCY_IN_FLIGHT` / `CONFLICT` | Same `Idempotency-Key` is currently in flight | Yes (after backoff) |
| `422` | `VALIDATION_ERROR` / `IDEMPOTENCY_KEY_REUSED` | Schema validation failed or `Idempotency-Key` reused with different body | No |
| `429` | `RATE_LIMIT_EXCEEDED` | Tenant sliding-window RPM or TPM exceeded (`Retry-After` header set) | Yes |
| `502` | `UPSTREAM_PROVIDER_ERROR` | Primary and all fallback LLM providers returned error | Yes |
| `503` | `CONTROL_PLANE_UNAVAILABLE` | Redis unavailable under `fail_closed` budget mode | Yes |
| `504` | `UPSTREAM_TIMEOUT` | Upstream LLM or warehouse exceeded configured timeout | Yes |

---

## 2. Public REST & SSE API Endpoints

### 2.1 LLM Gateway: `POST /v1/chat/completions`
Drop-in compatible with the OpenAI Python/JS SDK (`base_url="http://localhost:8000/v1"`).

**Headers:**
- `Authorization: Bearer fcp_live_<prefix>_<secret>` *(required)*
- `X-Request-Id: <uuid>` *(optional; generated if omitted, echoed back)*
- `Idempotency-Key: <client-intent-key>` *(optional; 24h retention, atomic claim + SHA-256 payload check)*
- `X-FinOps-Feature-Tag: <feature_name>` *(optional; e.g., `support-copilot`, for unit-economics attribution)*
- `X-FinOps-Cache-Control: default | no-cache | no-store` *(optional)*
- `X-FinOps-Routing-Mode: auto | fast | frontier` *(optional; overrides complexity router when tenant allows)*

**Request Body (Pydantic validated at boundary):**
```json
{
  "model": "auto",
  "messages": [
    {"role": "system", "content": "You are a concise support assistant."},
    {"role": "user", "content": "How do I reset my API key?"}
  ],
  "temperature": 0.1,
  "max_tokens": 512,
  "stream": false,
  "response_format": null,
  "tools": null
}
```

**Response Headers (Always Present on 200 OK — both sync & SSE):**
- `X-Request-Id`: correlation ID
- `X-FinOps-Cache-Status`: `HIT_L1 | HIT_SEMANTIC | MISS | BYPASS_POLICY | BYPASS_DEGRADED | BYPASS_LOADSHED`
- `X-FinOps-Routed-Model`: actual model executed (e.g., `gemini-2.0-flash` or `mock-fast-v1`)
- `X-FinOps-Route-Tier`: `fast | frontier | cached`
- `X-FinOps-Fallback-Used`: `true | false`
- `X-FinOps-Cost-USD`: exact 6-decimal settled cost (e.g., `0.000000` on cache hit, `0.000412` on miss)
- `X-FinOps-Saved-USD`: estimated savings vs baseline frontier model (e.g., `0.004200`)
- `X-FinOps-Budget-Remaining-USD`: tenant remaining monthly cap after reconciliation
- `X-FinOps-Gateway-Overhead-Ms`: measured control-plane overhead excluding upstream LLM time

**Streaming (`"stream": true`):**
- Returns `Content-Type: text/event-stream`, emitting OpenAI-compatible `data: {...}\n\n` chunks ending with a final usage chunk and `data: [DONE]\n\n`.
- On a semantic cache hit with `"stream": true`, replays the cached response as valid OpenAI SSE chunks (`X-FinOps-Cache-Status: HIT_SEMANTIC`, cost `0.000000`).

---

### 2.2 SQL Cost Interceptor: `POST /v1/sql/analyze` & `POST /v1/sql/execute`

**Request Body:**
```json
{
  "sql": "SELECT * FROM analytics.fct_events WHERE DATE(event_ts) = '2026-12-01'",
  "dialect": "bigquery",
  "feature_tag": "ad-hoc-bi",
  "dry_run_only": true
}
```

**Response (`200 OK` on `/v1/sql/analyze`; `200 OK` or `403 SQL_POLICY_BLOCKED` on `/v1/sql/execute`):**
```json
{
  "request_id": "req_01JFK...",
  "verdict": "BLOCKED",
  "dialect": "bigquery",
  "estimated_bytes": 536870912000,
  "billable_bytes": 536870912000,
  "estimated_micro_usd": 3051758,
  "estimated_usd": "3.051758",
  "max_allowed_usd": "0.250000",
  "violations": [
    {
      "rule_id": "NON_SARGABLE_PARTITION_FILTER",
      "severity": "BLOCK",
      "table": "analytics.fct_events",
      "column": "event_ts",
      "message": "Function DATE(event_ts) disables partition pruning and triggers a full table scan."
    },
    {
      "rule_id": "SELECT_STAR_WIDE_TABLE",
      "severity": "WARN",
      "table": "analytics.fct_events",
      "column": null,
      "message": "SELECT * on wide table (48 columns) inflates columnar scan bytes."
    }
  ],
  "suggested_rewrite": "SELECT event_id, tenant_id, event_ts, cost_usd\nFROM analytics.fct_events\nWHERE event_ts >= '2026-12-01 00:00:00' AND event_ts < '2026-12-02 00:00:00'",
  "estimated_rewrite_savings_pct": 94.2
}
```

---

### 2.3 Control Plane Admin, Analytics & Playground Endpoints (`/v1/admin/*`, `/v1/analytics/*`, `/`)

All Admin endpoints require `X-Admin-API-Key: <ADMIN_API_KEY>` (constant-time `hmac.compare_digest` verification, completely separate from tenant `Authorization: Bearer fcp_live_...` keys).

| Method & Path | Purpose |
|---|---|
| `GET /` | Linear-dark Playground & Policy Console UI (1-click team/key setup, AI & SQL testing, live ledger & CSV export) |
| `POST /v1/admin/tenants` | Upsert tenant policy (`monthly_cap_usd`, `rpm_limit`, `tpm_limit`, `max_sql_query_usd`, `cache_similarity_tau`, `degraded_budget_mode`) |
| `POST /v1/admin/tenants/{tenant_id}/keys` | Mint new API key (returns plaintext `fcp_live_...` secret **once**; stores SHA-256 hash only) |
| `DELETE /v1/admin/tenants/{tenant_id}/keys/{key_id}` | Immediately revoke API key and evict from auth cache |
| `DELETE /v1/admin/tenants/{tenant_id}/cache` (also `POST /v1/admin/cache/purge`) | Purge all L1 + L2 semantic cache entries for a tenant |
| `POST /v1/admin/ledger/flush` | Manually drain pending async ledger outbox batches into DuckDB/warehouse |
| `GET /v1/analytics/unit-economics?tenant_id=...` | Query unified spend & savings breakdown (LLM spend, SQL spend, cache hits, blocked SQL savings) |
| `GET /healthz` / `GET /readyz` | Liveness and dependency readiness probes (cloud provider, LLM backend, warehouse dialect, cache CB state) |
| `GET /metrics` | Prometheus scrape endpoint (bounded-cardinality RED/USE + `gen_ai.*` metrics) |

---

## 3. Hexagonal Port Contracts (`src/finops/ports/`)

Every adapter in `adapters/local/` and `adapters/gcp/` MUST conform to these exact `typing.Protocol` interfaces:

```python
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol

from finops.domain.models import (
    BudgetReservation,
    CacheCandidate,
    CacheEntry,
    ChatRequest,
    ChatResponse,
    ChatStreamChunk,
    LedgerEvent,
    RateLimitDecision,
    SqlEstimate,
    SqlExecutionResult,
)


class LLMProvider(Protocol):
    provider_name: str

    async def complete(self, request: ChatRequest, *, model: str, timeout_s: float) -> ChatResponse: ...
    def stream(self, request: ChatRequest, *, model: str, timeout_s: float) -> AsyncIterator[ChatStreamChunk]: ...


class EmbeddingProvider(Protocol):
    dimensions: int

    async def embed(self, text: str) -> list[float]: ...


class SemanticCacheStore(Protocol):
    async def get_exact(self, *, tenant_id: str, scope_key: str, prompt_sha256: str) -> CacheEntry | None: ...
    async def search_similar(
        self,
        *,
        tenant_id: str,
        scope_key: str,
        embedding: list[float],
        min_similarity: float,
        top_k: int = 3,
    ) -> list[CacheCandidate]: ...
    async def put(self, entry: CacheEntry) -> None: ...
    async def purge_tenant(self, *, tenant_id: str) -> int: ...


class BudgetRateLimiter(Protocol):
    async def check_and_reserve(
        self,
        *,
        tenant_id: str,
        reservation_id: str,
        month_key: str,
        rpm_limit: int,
        tpm_limit: int,
        estimated_tokens: int,
        estimated_micro_usd: int,
        monthly_cap_micro_usd: int,
        lease_ttl_s: int,
    ) -> tuple[RateLimitDecision, BudgetReservation | None]: ...

    async def reconcile(
        self,
        *,
        tenant_id: str,
        reservation_id: str,
        month_key: str,
        reserved_micro_usd: int,
        actual_micro_usd: int,
    ) -> int:
        """Returns updated remaining monthly budget in micro-USD."""
        ...


class WarehouseClient(Protocol):
    dialect: str

    async def estimate_query(self, *, sql: str, dialect: str) -> SqlEstimate: ...
    async def execute_readonly(self, *, sql: str, dialect: str, max_rows: int = 1000) -> SqlExecutionResult: ...
    async def write_ledger_batch(self, events: list[LedgerEvent]) -> int: ...


class EventLedgerPublisher(Protocol):
    async def publish(self, event: LedgerEvent) -> None: ...


class SecretVault(Protocol):
    def get_secret(self, name: str) -> str: ...
```

---

## 4. Database & Analytics Data Contracts

### 4.1 Operational PostgreSQL Schema (`pgvector`)
```sql
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE tenants (
    tenant_id               TEXT PRIMARY KEY,
    display_name            TEXT NOT NULL,
    monthly_cap_micro_usd   BIGINT NOT NULL CHECK (monthly_cap_micro_usd >= 0),
    rpm_limit               INTEGER NOT NULL CHECK (rpm_limit > 0),
    tpm_limit               INTEGER NOT NULL CHECK (tpm_limit > 0),
    max_sql_query_micro_usd BIGINT NOT NULL CHECK (max_sql_query_micro_usd >= 0),
    cache_similarity_tau    DOUBLE PRECISION NOT NULL DEFAULT 0.93 CHECK (cache_similarity_tau BETWEEN 0.70 AND 0.999),
    degraded_budget_mode    TEXT NOT NULL DEFAULT 'fail_closed' CHECK (degraded_budget_mode IN ('fail_closed', 'local_fallback')),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE api_keys (
    key_id        UUID PRIMARY KEY,
    tenant_id     TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    key_prefix    TEXT NOT NULL,
    key_sha256    TEXT NOT NULL UNIQUE,
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    revoked_at    TIMESTAMPTZ
);

CREATE TABLE idempotency_keys (
    tenant_id         TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    idempotency_key   TEXT NOT NULL,
    request_sha256    TEXT NOT NULL,
    state             TEXT NOT NULL CHECK (state IN ('in_progress', 'completed')),
    response_status   INTEGER,
    response_body     JSONB,
    response_headers  JSONB,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at        TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (tenant_id, idempotency_key)
);

CREATE TABLE semantic_cache_entries (
    entry_id          UUID PRIMARY KEY,
    tenant_id         TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    cache_scope_key   TEXT NOT NULL,
    prompt_sha256     TEXT NOT NULL,
    slot_signature    JSONB NOT NULL,
    embedding         VECTOR(384) NOT NULL,
    response_payload  JSONB NOT NULL,
    routed_model      TEXT NOT NULL,
    baseline_micro_usd BIGINT NOT NULL,
    hit_count         BIGINT NOT NULL DEFAULT 0,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at        TIMESTAMPTZ NOT NULL,
    UNIQUE (tenant_id, cache_scope_key, prompt_sha256)
);

CREATE INDEX idx_semcache_tenant_scope_exp
    ON semantic_cache_entries (tenant_id, cache_scope_key, expires_at);
CREATE INDEX idx_semcache_hnsw
    ON semantic_cache_entries USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
```

### 4.2 FinOps Ledger Event Schema & dbt Mart Contracts

Every event published to Redis Streams / Pub/Sub carries a globally unique `event_id` (UUIDv7) for idempotent deduplication:
- **`raw_llm_events` → `fct_llm_spend`:** `event_id` (PK), `event_ts`, `request_id`, `tenant_id`, `feature_tag`, `provider`, `requested_model`, `routed_model`, `route_tier`, `cache_status`, `fallback_used`, `is_streaming`, `input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_tokens`, `cost_micro_usd`, `baseline_frontier_micro_usd`, `saved_micro_usd`, `gateway_overhead_ms`, `upstream_latency_ms`, `pricing_version`.
- **`raw_sql_events` → `fct_warehouse_scans`:** `event_id` (PK), `event_ts`, `request_id`, `tenant_id`, `feature_tag`, `dialect`, `verdict` (`ALLOWED | WARN | BLOCKED`), `estimated_bytes`, `billable_bytes`, `estimated_micro_usd`, `actual_micro_usd`, `blocked_saved_micro_usd`, `violation_codes` (JSON array), `query_sha256`.
- **`mart_tenant_unit_economics` (Grain: `tenant_id`, `usage_date`, `feature_tag`):**
  - `llm_request_count`, `llm_cache_hit_count`, `llm_cache_hit_rate_pct`
  - `llm_actual_spend_usd`, `llm_cache_saved_usd`, `llm_router_saved_usd`
  - `sql_query_count`, `sql_blocked_count`, `sql_actual_spend_usd`, `sql_blocked_saved_usd`
  - `total_actual_spend_usd`, `total_saved_usd`, `effective_savings_pct`, `p95_gateway_overhead_ms`
