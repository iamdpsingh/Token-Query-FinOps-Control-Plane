"""Tenant-isolated PostgreSQL pgvector HNSW and in-memory semantic cache stores."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from typing import Any

from psycopg_pool import AsyncConnectionPool

from finops.domain.models import CacheCandidate, CacheEntry


def _cosine_similarity(a: list[float] | tuple[float, ...], b: tuple[float, ...]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _format_pgvector(vec: list[float] | tuple[float, ...]) -> str:
    return "[" + ",".join(f"{val:.8f}" for val in vec) + "]"


class InMemorySemanticCacheStore:
    """Tenant-scoped in-memory 2-tier cache store mirroring pgvector cosine HNSW semantics."""

    def __init__(self) -> None:
        self._entries: dict[tuple[str, str, str], CacheEntry] = {}

    async def get_exact(
        self,
        *,
        tenant_id: str,
        scope_key: str,
        prompt_sha256: str,
    ) -> CacheEntry | None:
        entry = self._entries.get((tenant_id, scope_key, prompt_sha256))
        if entry is None:
            return None
        if entry.expires_at <= datetime.now(tz=UTC):
            self._entries.pop((tenant_id, scope_key, prompt_sha256), None)
            return None
        return entry

    async def search_similar(
        self,
        *,
        tenant_id: str,
        scope_key: str,
        embedding: list[float],
        min_similarity: float,
        top_k: int = 3,
    ) -> list[CacheCandidate]:
        now = datetime.now(tz=UTC)
        matches: list[CacheCandidate] = []
        for entry in self._entries.values():
            # Mandatory tenant + scope isolation predicate
            if entry.tenant_id != tenant_id or entry.cache_scope_key != scope_key:
                continue
            if entry.expires_at <= now:
                continue
            sim = _cosine_similarity(embedding, entry.embedding)
            if sim >= min_similarity:
                matches.append(CacheCandidate(entry=entry, similarity=sim))
        matches.sort(key=lambda item: item.similarity, reverse=True)
        return matches[: max(1, top_k)]

    async def put(self, entry: CacheEntry) -> None:
        self._entries[(entry.tenant_id, entry.cache_scope_key, entry.prompt_sha256)] = entry

    async def purge_tenant(self, *, tenant_id: str) -> int:
        keys = [k for k in self._entries if k[0] == tenant_id]
        for key in keys:
            self._entries.pop(key, None)
        return len(keys)


class PgVectorCacheStore:
    """Production async PostgreSQL + pgvector HNSW implementation of SemanticCacheStore."""

    def __init__(self, pool: AsyncConnectionPool[Any]) -> None:
        self._pool = pool

    async def get_exact(
        self,
        *,
        tenant_id: str,
        scope_key: str,
        prompt_sha256: str,
    ) -> CacheEntry | None:
        sql = """
            SELECT entry_id::text, tenant_id, cache_scope_key, prompt_sha256,
                   slot_signature, response_payload, routed_model,
                   baseline_micro_usd, expires_at
            FROM semantic_cache_entries
            WHERE tenant_id = %s
              AND cache_scope_key = %s
              AND prompt_sha256 = %s
              AND expires_at > NOW()
        """
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(sql, (tenant_id, scope_key, prompt_sha256))
            row = await cur.fetchone()
        if row is None:
            return None
        return self._row_to_entry(row)

    async def search_similar(
        self,
        *,
        tenant_id: str,
        scope_key: str,
        embedding: list[float],
        min_similarity: float,
        top_k: int = 3,
    ) -> list[CacheCandidate]:
        vec_literal = _format_pgvector(embedding)
        sql = """
            SELECT entry_id::text, tenant_id, cache_scope_key, prompt_sha256,
                   slot_signature, response_payload, routed_model,
                   baseline_micro_usd, expires_at,
                   1.0 - (embedding <=> %s::vector) AS similarity
            FROM semantic_cache_entries
            WHERE tenant_id = %s
              AND cache_scope_key = %s
              AND expires_at > NOW()
              AND (1.0 - (embedding <=> %s::vector)) >= %s
            ORDER BY embedding <=> %s::vector
            LIMIT %s
        """
        params = (
            vec_literal,
            tenant_id,
            scope_key,
            vec_literal,
            min_similarity,
            vec_literal,
            max(1, top_k),
        )
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(sql, params)
            rows = await cur.fetchall()
        return [
            CacheCandidate(entry=self._row_to_entry(row[:9]), similarity=float(row[9]))
            for row in rows
        ]

    async def put(self, entry: CacheEntry) -> None:
        sql = """
            INSERT INTO semantic_cache_entries (
                entry_id, tenant_id, cache_scope_key, prompt_sha256,
                slot_signature, embedding, response_payload, routed_model,
                baseline_micro_usd, expires_at
            )
            VALUES (%s::uuid, %s, %s, %s, %s::jsonb, %s::vector, %s::jsonb, %s, %s, %s)
            ON CONFLICT (tenant_id, cache_scope_key, prompt_sha256) DO UPDATE SET
                slot_signature = EXCLUDED.slot_signature,
                embedding = EXCLUDED.embedding,
                response_payload = EXCLUDED.response_payload,
                routed_model = EXCLUDED.routed_model,
                baseline_micro_usd = EXCLUDED.baseline_micro_usd,
                expires_at = EXCLUDED.expires_at
        """
        slot_json = json.dumps({k: list(v) for k, v in entry.slot_signature.items()})
        payload_json = json.dumps({"content": entry.response_content})
        params = (
            entry.entry_id,
            entry.tenant_id,
            entry.cache_scope_key,
            entry.prompt_sha256,
            slot_json,
            _format_pgvector(entry.embedding),
            payload_json,
            entry.routed_model,
            entry.baseline_micro_usd,
            entry.expires_at,
        )
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(sql, params)
            await conn.commit()

    async def purge_tenant(self, *, tenant_id: str) -> int:
        sql = "DELETE FROM semantic_cache_entries WHERE tenant_id = %s"
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(sql, (tenant_id,))
            deleted = int(cur.rowcount or 0)
            await conn.commit()
        return deleted

    @staticmethod
    def _row_to_entry(row: tuple[Any, ...]) -> CacheEntry:
        raw_slots = row[4] if isinstance(row[4], dict) else {}
        slots: dict[str, tuple[str, ...]] = {
            str(k): tuple(str(x) for x in v) for k, v in raw_slots.items()
        }
        payload = row[5] if isinstance(row[5], dict) else {}
        return CacheEntry(
            entry_id=str(row[0]),
            tenant_id=str(row[1]),
            cache_scope_key=str(row[2]),
            prompt_sha256=str(row[3]),
            slot_signature=slots,
            embedding=(),
            response_content=str(payload.get("content", "")),
            routed_model=str(row[6]),
            baseline_micro_usd=int(row[7]),
            expires_at=row[8],
        )
