from __future__ import annotations

import asyncio

import pytest

from finops.adapters.local.postgres_store import (
    InMemoryIdempotencyStore,
    InMemoryTenantKeyStore,
)
from finops.domain.errors import (
    IdempotencyInFlightError,
    IdempotencyKeyReusedError,
    UnauthorizedError,
)
from finops.domain.models import TenantPolicy
from finops.services.auth_service import AuthService, hash_api_key
from finops.services.idempotency_service import IdempotencyService


def _sample_policy(tenant_id: str = "acme-prod") -> TenantPolicy:
    return TenantPolicy(
        tenant_id=tenant_id,
        display_name="Acme Corp",
        monthly_cap_micro_usd=500_000_000,
        rpm_limit=120,
        tpm_limit=100_000,
        max_sql_query_micro_usd=500_000,
    )


async def test_mint_and_authenticate_stores_only_sha256_hash() -> None:
    store = InMemoryTenantKeyStore()
    await store.upsert_tenant(_sample_policy())
    auth = AuthService(store=store, cache_ttl_s=60.0)

    minted = await auth.mint_api_key("acme-prod")
    assert minted.plaintext_key.startswith("fcp_live_")
    assert minted.key_prefix in minted.plaintext_key

    # Store must never hold the plaintext key
    stored = await store.get_active_key_by_hash(hash_api_key(minted.plaintext_key))
    assert stored is not None
    assert stored.key_sha256 != minted.plaintext_key
    assert minted.plaintext_key not in repr(stored)

    # First auth populates cache; second auth serves from cache
    policy1 = await auth.authenticate(f"Bearer {minted.plaintext_key}")
    policy2 = await auth.authenticate(f"Bearer {minted.plaintext_key}")
    assert policy1.tenant_id == "acme-prod"
    assert policy2.tenant_id == "acme-prod"


async def test_revoking_api_key_immediately_evicts_auth_cache() -> None:
    store = InMemoryTenantKeyStore()
    await store.upsert_tenant(_sample_policy())
    auth = AuthService(store=store, cache_ttl_s=300.0)

    minted = await auth.mint_api_key("acme-prod")
    await auth.authenticate(f"Bearer {minted.plaintext_key}")

    revoked = await auth.revoke_api_key(tenant_id="acme-prod", key_id=minted.key_id)
    assert revoked is True

    with pytest.raises(UnauthorizedError):
        await auth.authenticate(f"Bearer {minted.plaintext_key}")


async def test_authenticate_rejects_missing_or_malformed_headers() -> None:
    store = InMemoryTenantKeyStore()
    auth = AuthService(store=store)

    for bad_header in ("", "Basic abc", "Bearer ", "Bearer fcp_live_unknown"):
        with pytest.raises(UnauthorizedError):
            await auth.authenticate(bad_header)


async def test_idempotency_replays_completed_and_rejects_payload_mismatch() -> None:
    store = InMemoryIdempotencyStore()
    svc = IdempotencyService(store=store)
    payload = {"model": "auto", "messages": [{"role": "user", "content": "hi"}]}

    first = await svc.claim_or_replay(
        tenant_id="acme-prod",
        idempotency_key="intent-1",
        payload=payload,
    )
    assert first.replayed is False

    # Reusing same key while in-flight raises 409
    with pytest.raises(IdempotencyInFlightError):
        await svc.claim_or_replay(
            tenant_id="acme-prod",
            idempotency_key="intent-1",
            payload=payload,
        )

    # Reusing same key with a DIFFERENT payload raises 422
    with pytest.raises(IdempotencyKeyReusedError):
        await svc.claim_or_replay(
            tenant_id="acme-prod",
            idempotency_key="intent-1",
            payload={"model": "auto", "messages": [{"role": "user", "content": "different"}]},
        )

    await svc.complete(
        tenant_id="acme-prod",
        idempotency_key="intent-1",
        response_status=200,
        response_body={"id": "chatcmpl-1", "choices": []},
        response_headers={"X-FinOps-Cost-USD": "0.000100"},
    )

    replayed = await svc.claim_or_replay(
        tenant_id="acme-prod",
        idempotency_key="intent-1",
        payload=payload,
    )
    assert replayed.replayed is True
    assert replayed.response_status == 200
    assert replayed.response_body == {"id": "chatcmpl-1", "choices": []}
    assert replayed.response_headers == {"X-FinOps-Cost-USD": "0.000100"}


async def test_idempotency_atomic_claim_allows_exactly_one_winner_under_concurrency() -> None:
    store = InMemoryIdempotencyStore()
    svc = IdempotencyService(store=store)
    payload = {"model": "auto", "messages": [{"role": "user", "content": "race"}]}

    async def attempt() -> str:
        try:
            outcome = await svc.claim_or_replay(
                tenant_id="acme-prod",
                idempotency_key="storm-key",
                payload=payload,
            )
            return "claimed" if not outcome.replayed else "replayed"
        except IdempotencyInFlightError:
            return "in_flight"

    results = await asyncio.gather(*(attempt() for _ in range(20)))
    assert results.count("claimed") == 1
    assert results.count("in_flight") == 19
