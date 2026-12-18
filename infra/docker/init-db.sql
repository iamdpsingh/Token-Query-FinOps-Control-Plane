-- Aegis FinOps Control Plane — Operational PostgreSQL + pgvector Schema
-- Canonical contract: docs/API_CONTRACTS.md §4.1

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS tenants (
    tenant_id               TEXT PRIMARY KEY,
    display_name            TEXT NOT NULL,
    monthly_cap_micro_usd   BIGINT NOT NULL CHECK (monthly_cap_micro_usd >= 0),
    rpm_limit               INTEGER NOT NULL CHECK (rpm_limit > 0),
    tpm_limit               INTEGER NOT NULL CHECK (tpm_limit > 0),
    max_sql_query_micro_usd BIGINT NOT NULL CHECK (max_sql_query_micro_usd >= 0),
    cache_similarity_tau    DOUBLE PRECISION NOT NULL DEFAULT 0.93
        CHECK (cache_similarity_tau BETWEEN 0.70 AND 0.999),
    degraded_budget_mode    TEXT NOT NULL DEFAULT 'fail_closed'
        CHECK (degraded_budget_mode IN ('fail_closed', 'local_fallback')),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS api_keys (
    key_id        UUID PRIMARY KEY,
    tenant_id     TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    key_prefix    TEXT NOT NULL,
    key_sha256    TEXT NOT NULL UNIQUE,
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    revoked_at    TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_api_keys_tenant_active
    ON api_keys (tenant_id, is_active);

CREATE TABLE IF NOT EXISTS idempotency_keys (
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

CREATE INDEX IF NOT EXISTS idx_idempotency_expires
    ON idempotency_keys (expires_at);

CREATE TABLE IF NOT EXISTS semantic_cache_entries (
    entry_id           UUID PRIMARY KEY,
    tenant_id          TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
    cache_scope_key    TEXT NOT NULL,
    prompt_sha256      TEXT NOT NULL,
    slot_signature     JSONB NOT NULL,
    embedding          VECTOR(384) NOT NULL,
    response_payload   JSONB NOT NULL,
    routed_model       TEXT NOT NULL,
    baseline_micro_usd BIGINT NOT NULL CHECK (baseline_micro_usd >= 0),
    hit_count          BIGINT NOT NULL DEFAULT 0,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at         TIMESTAMPTZ NOT NULL,
    UNIQUE (tenant_id, cache_scope_key, prompt_sha256)
);

CREATE INDEX IF NOT EXISTS idx_semcache_tenant_scope_exp
    ON semantic_cache_entries (tenant_id, cache_scope_key, expires_at);

CREATE INDEX IF NOT EXISTS idx_semcache_hnsw
    ON semantic_cache_entries USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
