"""PostgreSQL (async psycopg pool) and atomic in-memory stores for tenants, keys & idempotency."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

from psycopg_pool import AsyncConnectionPool

from finops.domain.models import DegradedBudgetMode, TenantPolicy
from finops.ports.interfaces import IdempotencyRecord, StoredApiKey


class InMemoryTenantKeyStore:
    """Atomic in-memory TenantKeyStore for offline unit/contract tests and local demos."""

    def __init__(self) -> None:
        self._tenants: dict[str, TenantPolicy] = {}
        self._keys_by_hash: dict[str, StoredApiKey] = {}
        self._keys_by_id: dict[str, StoredApiKey] = {}

    async def get_tenant(self, tenant_id: str) -> TenantPolicy | None:
        return self._tenants.get(tenant_id)

    async def upsert_tenant(self, policy: TenantPolicy) -> TenantPolicy:
        self._tenants[policy.tenant_id] = policy
        return policy

    async def get_active_key_by_hash(self, key_sha256: str) -> StoredApiKey | None:
        record = self._keys_by_hash.get(key_sha256)
        if record is None or not record.is_active:
            return None
        return record

    async def create_api_key(self, record: StoredApiKey) -> StoredApiKey:
        self._keys_by_hash[record.key_sha256] = record
        self._keys_by_id[record.key_id] = record
        return record

    async def revoke_api_key(self, *, tenant_id: str, key_id: str) -> bool:
        existing = self._keys_by_id.get(key_id)
        if existing is None or existing.tenant_id != tenant_id or not existing.is_active:
            return False
        revoked = StoredApiKey(
            key_id=existing.key_id,
            tenant_id=existing.tenant_id,
            key_prefix=existing.key_prefix,
            key_sha256=existing.key_sha256,
            is_active=False,
        )
        self._keys_by_id[key_id] = revoked
        self._keys_by_hash[existing.key_sha256] = revoked
        return True


class InMemoryIdempotencyStore:
    """Atomic asyncio-locked IdempotencyStore mirroring Postgres UNIQUE constraint semantics."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._records: dict[tuple[str, str], IdempotencyRecord] = {}

    async def claim(
        self,
        *,
        tenant_id: str,
        idempotency_key: str,
        request_sha256: str,
        expires_at: datetime,
    ) -> IdempotencyRecord | None:
        composite = (tenant_id, idempotency_key)
        now = datetime.now(tz=UTC)
        async with self._lock:
            existing = self._records.get(composite)
            if existing is not None and existing.expires_at > now:
                return existing
            self._records[composite] = IdempotencyRecord(
                tenant_id=tenant_id,
                idempotency_key=idempotency_key,
                request_sha256=request_sha256,
                state="in_progress",
                response_status=None,
                response_body=None,
                response_headers=None,
                expires_at=expires_at,
            )
            return None

    async def complete(
        self,
        *,
        tenant_id: str,
        idempotency_key: str,
        response_status: int,
        response_body: dict[str, Any],
        response_headers: dict[str, str],
    ) -> None:
        composite = (tenant_id, idempotency_key)
        async with self._lock:
            existing = self._records.get(composite)
            if existing is None:
                return
            self._records[composite] = IdempotencyRecord(
                tenant_id=existing.tenant_id,
                idempotency_key=existing.idempotency_key,
                request_sha256=existing.request_sha256,
                state="completed",
                response_status=response_status,
                response_body=response_body,
                response_headers=response_headers,
                expires_at=existing.expires_at,
            )


class PostgresTenantKeyStore:
    """Production async PostgreSQL implementation of TenantKeyStore."""

    def __init__(self, pool: AsyncConnectionPool[Any]) -> None:
        self._pool = pool

    async def get_tenant(self, tenant_id: str) -> TenantPolicy | None:
        sql = """
            SELECT tenant_id, display_name, monthly_cap_micro_usd, rpm_limit,
                   tpm_limit, max_sql_query_micro_usd, cache_similarity_tau,
                   degraded_budget_mode
            FROM tenants
            WHERE tenant_id = %s
        """
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(sql, (tenant_id,))
            row = await cur.fetchone()
        if row is None:
            return None
        return TenantPolicy(
            tenant_id=str(row[0]),
            display_name=str(row[1]),
            monthly_cap_micro_usd=int(row[2]),
            rpm_limit=int(row[3]),
            tpm_limit=int(row[4]),
            max_sql_query_micro_usd=int(row[5]),
            cache_similarity_tau=float(row[6]),
            degraded_budget_mode=DegradedBudgetMode(str(row[7])),
        )

    async def upsert_tenant(self, policy: TenantPolicy) -> TenantPolicy:
        sql = """
            INSERT INTO tenants (
                tenant_id, display_name, monthly_cap_micro_usd, rpm_limit,
                tpm_limit, max_sql_query_micro_usd, cache_similarity_tau,
                degraded_budget_mode, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())
            ON CONFLICT (tenant_id) DO UPDATE SET
                display_name = EXCLUDED.display_name,
                monthly_cap_micro_usd = EXCLUDED.monthly_cap_micro_usd,
                rpm_limit = EXCLUDED.rpm_limit,
                tpm_limit = EXCLUDED.tpm_limit,
                max_sql_query_micro_usd = EXCLUDED.max_sql_query_micro_usd,
                cache_similarity_tau = EXCLUDED.cache_similarity_tau,
                degraded_budget_mode = EXCLUDED.degraded_budget_mode,
                updated_at = NOW()
        """
        params = (
            policy.tenant_id,
            policy.display_name,
            policy.monthly_cap_micro_usd,
            policy.rpm_limit,
            policy.tpm_limit,
            policy.max_sql_query_micro_usd,
            policy.cache_similarity_tau,
            policy.degraded_budget_mode.value,
        )
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(sql, params)
            await conn.commit()
        return policy

    async def get_active_key_by_hash(self, key_sha256: str) -> StoredApiKey | None:
        sql = """
            SELECT key_id::text, tenant_id, key_prefix, key_sha256, is_active
            FROM api_keys
            WHERE key_sha256 = %s AND is_active = TRUE
        """
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(sql, (key_sha256,))
            row = await cur.fetchone()
        if row is None:
            return None
        return StoredApiKey(
            key_id=str(row[0]),
            tenant_id=str(row[1]),
            key_prefix=str(row[2]),
            key_sha256=str(row[3]),
            is_active=bool(row[4]),
        )

    async def create_api_key(self, record: StoredApiKey) -> StoredApiKey:
        sql = """
            INSERT INTO api_keys (key_id, tenant_id, key_prefix, key_sha256, is_active)
            VALUES (%s::uuid, %s, %s, %s, %s)
        """
        params = (
            record.key_id,
            record.tenant_id,
            record.key_prefix,
            record.key_sha256,
            record.is_active,
        )
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(sql, params)
            await conn.commit()
        return record

    async def revoke_api_key(self, *, tenant_id: str, key_id: str) -> bool:
        sql = """
            UPDATE api_keys
            SET is_active = FALSE, revoked_at = NOW()
            WHERE tenant_id = %s AND key_id = %s::uuid AND is_active = TRUE
        """
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(sql, (tenant_id, key_id))
            updated = int(cur.rowcount or 0) > 0
            await conn.commit()
        return updated


class PostgresIdempotencyStore:
    """Production async PostgreSQL implementation using atomic PRIMARY KEY claim."""

    def __init__(self, pool: AsyncConnectionPool[Any]) -> None:
        self._pool = pool

    async def claim(
        self,
        *,
        tenant_id: str,
        idempotency_key: str,
        request_sha256: str,
        expires_at: datetime,
    ) -> IdempotencyRecord | None:
        delete_expired_sql = """
            DELETE FROM idempotency_keys
            WHERE tenant_id = %s AND idempotency_key = %s AND expires_at <= NOW()
        """
        insert_sql = """
            INSERT INTO idempotency_keys (
                tenant_id, idempotency_key, request_sha256, state, expires_at
            )
            VALUES (%s, %s, %s, 'in_progress', %s)
            ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
            RETURNING tenant_id
        """
        select_sql = """
            SELECT tenant_id, idempotency_key, request_sha256, state,
                   response_status, response_body, response_headers, expires_at
            FROM idempotency_keys
            WHERE tenant_id = %s AND idempotency_key = %s
        """
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(delete_expired_sql, (tenant_id, idempotency_key))
            await cur.execute(
                insert_sql,
                (tenant_id, idempotency_key, request_sha256, expires_at),
            )
            inserted = await cur.fetchone()
            if inserted is not None:
                await conn.commit()
                return None
            await cur.execute(select_sql, (tenant_id, idempotency_key))
            row = await cur.fetchone()
            await conn.commit()
        if row is None:
            return None
        return IdempotencyRecord(
            tenant_id=str(row[0]),
            idempotency_key=str(row[1]),
            request_sha256=str(row[2]),
            state=str(row[3]),
            response_status=int(row[4]) if row[4] is not None else None,
            response_body=dict(row[5]) if isinstance(row[5], dict) else None,
            response_headers=dict(row[6]) if isinstance(row[6], dict) else None,
            expires_at=row[7],
        )

    async def complete(
        self,
        *,
        tenant_id: str,
        idempotency_key: str,
        response_status: int,
        response_body: dict[str, Any],
        response_headers: dict[str, str],
    ) -> None:
        sql = """
            UPDATE idempotency_keys
            SET state = 'completed',
                response_status = %s,
                response_body = %s::jsonb,
                response_headers = %s::jsonb
            WHERE tenant_id = %s AND idempotency_key = %s
        """
        params = (
            response_status,
            json.dumps(response_body),
            json.dumps(response_headers),
            tenant_id,
            idempotency_key,
        )
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(sql, params)
            await conn.commit()
