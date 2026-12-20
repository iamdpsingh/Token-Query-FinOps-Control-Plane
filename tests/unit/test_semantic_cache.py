from __future__ import annotations

import asyncio

from finops.adapters.local.fastembed_provider import DeterministicHashEmbeddingProvider
from finops.adapters.local.pgvector_cache import InMemorySemanticCacheStore
from finops.domain.models import CacheCandidate, CacheEntry, CacheStatus, ChatMessage, ChatRequest
from finops.services.semantic_cache_service import SemanticCacheService


def _req(tenant_id: str, prompt: str) -> ChatRequest:
    return ChatRequest(
        tenant_id=tenant_id,
        model="auto",
        messages=(ChatMessage(role="user", content=prompt),),
        temperature=0.0,
    )


async def test_zero_cross_tenant_cache_leakage_canary() -> None:
    store = InMemorySemanticCacheStore()
    embedder = DeterministicHashEmbeddingProvider()
    svc = SemanticCacheService(store=store, embedder=embedder)

    req_a = _req("tenant-a", "How do I rotate my production API key?")
    miss_a = await svc.lookup(request=req_a, model_policy_id="auto-v1", similarity_tau=0.80)
    assert miss_a.status is CacheStatus.MISS

    await svc.store_entry(
        request=req_a,
        lookup_result=miss_a,
        response_content="Tenant A confidential key rotation instructions.",
        routed_model="mock-fast-v1",
        baseline_micro_usd=500,
    )

    # Tenant A gets exact L1 hit
    hit_a = await svc.lookup(request=req_a, model_policy_id="auto-v1", similarity_tau=0.80)
    assert hit_a.status is CacheStatus.HIT_L1
    assert hit_a.entry is not None
    assert "Tenant A confidential" in hit_a.entry.response_content

    # Tenant B sends the EXACT SAME prompt -> MUST NEVER HIT (0.0% cross-tenant leak)
    req_b = _req("tenant-b", "How do I rotate my production API key?")
    miss_b = await svc.lookup(request=req_b, model_policy_id="auto-v1", similarity_tau=0.50)
    assert miss_b.status is CacheStatus.MISS
    assert miss_b.entry is None


async def test_semantic_cache_hits_paraphrase_and_blocks_temporal_trap() -> None:
    store = InMemorySemanticCacheStore()
    embedder = DeterministicHashEmbeddingProvider()
    svc = SemanticCacheService(store=store, embedder=embedder)

    seed = _req("acme-prod", "Summarize Q3 2026 enterprise revenue growth drivers")
    miss = await svc.lookup(request=seed, model_policy_id="auto-v1", similarity_tau=0.65)
    await svc.store_entry(
        request=seed,
        lookup_result=miss,
        response_content="Q3 2026 revenue grew 34% YoY.",
        routed_model="mock-fast-v1",
        baseline_micro_usd=1_000,
    )

    # Close paraphrase with SAME temporal slot (Q3 2026) -> HIT_SEMANTIC
    paraphrase = _req("acme-prod", "Summarize Q3 2026 enterprise revenue growth factors")
    hit = await svc.lookup(request=paraphrase, model_policy_id="auto-v1", similarity_tau=0.65)
    assert hit.status is CacheStatus.HIT_SEMANTIC
    assert hit.entry is not None
    assert hit.entry.response_content == "Q3 2026 revenue grew 34% YoY."

    # Adversarial Q4 swap -> high cosine similarity, REJECTED by temporal slot guard
    trap = _req("acme-prod", "Summarize Q4 2026 enterprise revenue growth drivers")
    rejected = await svc.lookup(request=trap, model_policy_id="auto-v1", similarity_tau=0.65)
    assert rejected.status is CacheStatus.MISS
    assert rejected.guard_rejected_reason == "slot_mismatch:temporal"


async def test_50_concurrent_identical_misses_trigger_exactly_one_upstream_call() -> None:
    store = InMemorySemanticCacheStore()
    embedder = DeterministicHashEmbeddingProvider()
    svc = SemanticCacheService(store=store, embedder=embedder)

    req = _req("acme-prod", "What is the SLA uptime guarantee for enterprise tier?")
    miss = await svc.lookup(request=req, model_policy_id="auto-v1", similarity_tau=0.93)
    assert miss.status is CacheStatus.MISS

    upstream_calls = 0

    async def upstream() -> tuple[str, str, int]:
        nonlocal upstream_calls
        upstream_calls += 1
        await asyncio.sleep(0.02)
        return ("Enterprise SLA is 99.95% uptime.", "mock-fast-v1", 800)

    results = await asyncio.gather(
        *(svc.coalesce_miss(request=req, lookup_result=miss, leader_fn=upstream) for _ in range(50))
    )
    assert upstream_calls == 1
    statuses = [status for status, _ in results]
    assert statuses.count(CacheStatus.MISS) == 1
    assert statuses.count(CacheStatus.HIT_L1) == 49
    assert all(entry.response_content == "Enterprise SLA is 99.95% uptime." for _, entry in results)


class _BrokenCacheStore:
    def __init__(self) -> None:
        self.calls = 0

    async def get_exact(
        self,
        *,
        tenant_id: str,
        scope_key: str,
        prompt_sha256: str,
    ) -> CacheEntry | None:
        self.calls += 1
        raise RuntimeError("Postgres connection pool exhausted")

    async def search_similar(
        self,
        *,
        tenant_id: str,
        scope_key: str,
        embedding: list[float],
        min_similarity: float,
        top_k: int = 3,
    ) -> list[CacheCandidate]:
        raise RuntimeError("Postgres connection pool exhausted")

    async def put(self, entry: CacheEntry) -> None:
        raise RuntimeError("Postgres connection pool exhausted")

    async def purge_tenant(self, *, tenant_id: str) -> int:
        return 0


async def test_cache_circuit_breaker_fails_open_on_postgres_outage() -> None:
    broken_store = _BrokenCacheStore()
    svc = SemanticCacheService(
        store=broken_store,
        embedder=DeterministicHashEmbeddingProvider(),
        cb_failure_threshold=3,
        cb_cooldown_s=60.0,
    )
    req = _req("acme-prod", "Explain rate limiting")

    for _ in range(3):
        res = await svc.lookup(request=req, model_policy_id="auto-v1", similarity_tau=0.93)
        assert res.status is CacheStatus.BYPASS_DEGRADED

    assert svc.circuit_breaker_open is True
    assert broken_store.calls == 3

    # Subsequent calls short-circuit without touching broken Postgres
    res4 = await svc.lookup(request=req, model_policy_id="auto-v1", similarity_tau=0.93)
    assert res4.status is CacheStatus.BYPASS_DEGRADED
    assert broken_store.calls == 3


async def test_purge_tenant_clears_only_target_tenant_entries() -> None:
    store = InMemorySemanticCacheStore()
    embedder = DeterministicHashEmbeddingProvider()
    svc = SemanticCacheService(store=store, embedder=embedder)

    for tenant in ("tenant-a", "tenant-b"):
        r = _req(tenant, "How do I invite teammates?")
        m = await svc.lookup(request=r, model_policy_id="auto-v1", similarity_tau=0.93)
        await svc.store_entry(
            request=r,
            lookup_result=m,
            response_content=f"Guide for {tenant}",
            routed_model="mock-fast-v1",
            baseline_micro_usd=200,
        )

    deleted = await svc.purge_tenant("tenant-a")
    assert deleted == 1
    assert (
        await svc.lookup(
            request=_req("tenant-a", "How do I invite teammates?"),
            model_policy_id="auto-v1",
            similarity_tau=0.93,
        )
    ).status is CacheStatus.MISS
    assert (
        await svc.lookup(
            request=_req("tenant-b", "How do I invite teammates?"),
            model_policy_id="auto-v1",
            similarity_tau=0.93,
        )
    ).status is CacheStatus.HIT_L1


class _FakeCursor:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self._rows = rows
        self.executed: list[tuple[str, tuple[object, ...]]] = []
        self.rowcount = len(rows)

    async def __aenter__(self) -> _FakeCursor:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def execute(self, sql: str, params: tuple[object, ...]) -> None:
        self.executed.append((sql, params))

    async def fetchone(self) -> tuple[object, ...] | None:
        return self._rows[0] if self._rows else None

    async def fetchall(self) -> list[tuple[object, ...]]:
        return list(self._rows)


class _FakeConn:
    def __init__(self, cursor: _FakeCursor) -> None:
        self._cursor = cursor
        self.committed = False

    async def __aenter__(self) -> _FakeConn:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    def cursor(self) -> _FakeCursor:
        return self._cursor

    async def commit(self) -> None:
        self.committed = True


class _FakePool:
    def __init__(self, cursor: _FakeCursor) -> None:
        self.conn = _FakeConn(cursor)

    def connection(self) -> _FakeConn:
        return self.conn


async def test_pgvector_store_binds_tenant_and_scope_predicates() -> None:
    from datetime import UTC, datetime, timedelta
    from typing import Any, cast

    from finops.adapters.local.pgvector_cache import PgVectorCacheStore

    exp = datetime.now(tz=UTC) + timedelta(hours=1)
    row = (
        "00000000-0000-0000-0000-000000000001",
        "acme-prod",
        "scope-1",
        "sha-1",
        {"temporal": ["q3"]},
        {"content": "cached answer"},
        "mock-fast-v1",
        500,
        exp,
        0.96,
    )
    cursor = _FakeCursor([row])
    store = PgVectorCacheStore(pool=cast(Any, _FakePool(cursor)))

    exact = await store.get_exact(tenant_id="acme-prod", scope_key="scope-1", prompt_sha256="sha-1")
    assert exact is not None
    assert exact.response_content == "cached answer"
    assert "WHERE tenant_id = %s" in cursor.executed[0][0]
    assert "cache_scope_key = %s" in cursor.executed[0][0]

    candidates = await store.search_similar(
        tenant_id="acme-prod",
        scope_key="scope-1",
        embedding=[0.1, 0.2],
        min_similarity=0.93,
    )
    assert len(candidates) == 1
    assert candidates[0].similarity == 0.96

    await store.put(exact)
    deleted = await store.purge_tenant(tenant_id="acme-prod")
    assert deleted == 1


async def test_fastembed_provider_sheds_load_when_queue_saturated() -> None:
    import pytest

    from finops.adapters.local.fastembed_provider import (
        EmbeddingLoadShedError,
        FastEmbedLocalProvider,
    )
    from finops.domain.models import CacheControlMode

    provider = FastEmbedLocalProvider(max_workers=1, queue_limit=1)
    provider._in_flight = 1
    try:
        with pytest.raises(EmbeddingLoadShedError):
            await provider.embed("overflow test")

        svc = SemanticCacheService(store=InMemorySemanticCacheStore(), embedder=provider)
        res = await svc.lookup(
            request=_req("acme-prod", "overflow prompt"),
            model_policy_id="auto-v1",
            similarity_tau=0.93,
        )
        assert res.status is CacheStatus.BYPASS_LOADSHED

        bypass_req = ChatRequest(
            tenant_id="acme-prod",
            model="auto",
            messages=(ChatMessage(role="user", content="creative story"),),
            temperature=0.8,
            cache_control=CacheControlMode.NO_STORE,
        )
        pol = await svc.lookup(request=bypass_req, model_policy_id="auto-v1", similarity_tau=0.93)
        assert pol.status is CacheStatus.BYPASS_POLICY
        assert (
            await svc.store_entry(
                request=bypass_req,
                lookup_result=pol,
                response_content="x",
                routed_model="m",
                baseline_micro_usd=1,
            )
            is None
        )
    finally:
        provider.close()
