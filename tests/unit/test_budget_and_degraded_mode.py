from __future__ import annotations

import asyncio

import pytest

from finops.adapters.local.redis_budget import (
    RECONCILE_LUA_PATH,
    RESERVE_LUA_PATH,
    InMemoryAtomicBudgetLimiter,
)
from finops.domain.errors import (
    BudgetExceededError,
    ControlPlaneUnavailableError,
    RateLimitExceededError,
)
from finops.domain.models import (
    BudgetReservation,
    DegradedBudgetMode,
    RateLimitDecision,
    TenantPolicy,
)
from finops.services.budget_service import BudgetGuardService


def _policy(
    *,
    cap_micro_usd: int = 50_000,
    rpm: int = 1000,
    tpm: int = 1_000_000,
    mode: DegradedBudgetMode = DegradedBudgetMode.FAIL_CLOSED,
) -> TenantPolicy:
    return TenantPolicy(
        tenant_id="acme-prod",
        display_name="Acme Corp",
        monthly_cap_micro_usd=cap_micro_usd,
        rpm_limit=rpm,
        tpm_limit=tpm,
        max_sql_query_micro_usd=500_000,
        degraded_budget_mode=mode,
    )


def test_lua_scripts_exist_and_use_atomic_hash_ops() -> None:
    reserve_src = RESERVE_LUA_PATH.read_text(encoding="utf-8")
    reconcile_src = RECONCILE_LUA_PATH.read_text(encoding="utf-8")
    assert "BUDGET_EXCEEDED" in reserve_src
    assert "RATE_LIMITED" in reserve_src
    assert "HDEL" in reserve_src
    assert "HDEL" in reconcile_src
    assert "spent" in reconcile_src


async def test_50_concurrent_requests_never_exceed_hard_budget_cap() -> None:
    limiter = InMemoryAtomicBudgetLimiter()
    guard = BudgetGuardService(limiter=limiter)
    policy = _policy(cap_micro_usd=50_000)  # $0.05 exact cap

    async def execute_call() -> str:
        try:
            handle = await guard.reserve_or_raise(
                policy=policy,
                estimated_tokens=500,
                estimated_micro_usd=10_000,  # $0.01 estimated per call -> max 5 concurrent
                month_key="2026-12",
            )
        except BudgetExceededError:
            return "blocked"
        await asyncio.sleep(0.005)
        await guard.reconcile(handle=handle, actual_micro_usd=8_000)
        return "succeeded"

    outcomes = await asyncio.gather(*(execute_call() for _ in range(50)))
    assert outcomes.count("succeeded") == 5
    assert outcomes.count("blocked") == 45
    assert limiter.get_settled_spend_micro_usd("acme-prod", "2026-12") == 40_000
    assert limiter.get_settled_spend_micro_usd("acme-prod", "2026-12") <= 50_000
    assert limiter.get_reserved_micro_usd("acme-prod", "2026-12") == 0


async def test_reconcile_releases_reservation_on_cache_hit_and_is_idempotent() -> None:
    limiter = InMemoryAtomicBudgetLimiter()
    guard = BudgetGuardService(limiter=limiter)
    policy = _policy(cap_micro_usd=20_000)

    handle = await guard.reserve_or_raise(
        policy=policy,
        estimated_tokens=200,
        estimated_micro_usd=15_000,
        month_key="2026-12",
    )
    assert limiter.get_reserved_micro_usd("acme-prod", "2026-12") == 15_000

    remaining1 = await guard.reconcile(handle=handle, actual_micro_usd=0)
    remaining2 = await guard.reconcile(handle=handle, actual_micro_usd=0)
    assert remaining1 == 20_000
    assert remaining2 == 20_000
    assert limiter.get_reserved_micro_usd("acme-prod", "2026-12") == 0
    assert limiter.get_settled_spend_micro_usd("acme-prod", "2026-12") == 0


async def test_expired_lease_is_reaped_automatically_after_crash() -> None:
    limiter = InMemoryAtomicBudgetLimiter()
    limiter.set_clock_for_test(1_700_000_000.0)
    guard = BudgetGuardService(limiter=limiter, default_lease_ttl_s=30)
    policy = _policy(cap_micro_usd=10_000)

    # First worker reserves entire cap and "crashes" without reconciling
    await guard.reserve_or_raise(
        policy=policy,
        estimated_tokens=100,
        estimated_micro_usd=10_000,
        month_key="2026-12",
    )
    with pytest.raises(BudgetExceededError):
        await guard.reserve_or_raise(
            policy=policy,
            estimated_tokens=100,
            estimated_micro_usd=5_000,
            month_key="2026-12",
        )

    # Advance clock past 30s lease TTL -> next request reaps orphaned lease cleanly
    limiter.set_clock_for_test(1_700_000_035.0)
    handle = await guard.reserve_or_raise(
        policy=policy,
        estimated_tokens=100,
        estimated_micro_usd=5_000,
        month_key="2026-12",
    )
    assert handle.reservation.remaining_micro_usd == 5_000


async def test_sliding_window_rate_limit_enforces_rpm_and_tpm() -> None:
    limiter = InMemoryAtomicBudgetLimiter()
    limiter.set_clock_for_test(1_700_000_030.0)
    guard = BudgetGuardService(limiter=limiter)
    policy = _policy(cap_micro_usd=1_000_000, rpm=2, tpm=500)

    await guard.reserve_or_raise(policy=policy, estimated_tokens=100, estimated_micro_usd=100)
    await guard.reserve_or_raise(policy=policy, estimated_tokens=100, estimated_micro_usd=100)

    with pytest.raises(RateLimitExceededError) as exc_info:
        await guard.reserve_or_raise(policy=policy, estimated_tokens=100, estimated_micro_usd=100)
    assert exc_info.value.retry_after_s >= 1


class _FailingRedisLimiter:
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
    ) -> tuple[RateLimitDecision, BudgetReservation | None]:
        raise ControlPlaneUnavailableError("Redis connection refused")

    async def reconcile(
        self,
        *,
        tenant_id: str,
        reservation_id: str,
        month_key: str,
        reserved_micro_usd: int,
        actual_micro_usd: int,
    ) -> int:
        raise ControlPlaneUnavailableError("Redis connection refused")


async def test_redis_outage_honors_fail_closed_and_local_fallback_modes() -> None:
    guard = BudgetGuardService(limiter=_FailingRedisLimiter(), local_fallback_ratio=0.20)

    strict_policy = _policy(rpm=10, mode=DegradedBudgetMode.FAIL_CLOSED)
    with pytest.raises(ControlPlaneUnavailableError):
        await guard.reserve_or_raise(
            policy=strict_policy,
            estimated_tokens=100,
            estimated_micro_usd=500,
        )

    fallback_policy = _policy(rpm=10, mode=DegradedBudgetMode.LOCAL_FALLBACK)
    # 20% of 10 RPM = 2 requests admitted, 3rd blocked with 429
    h1 = await guard.reserve_or_raise(
        policy=fallback_policy, estimated_tokens=100, estimated_micro_usd=500
    )
    h2 = await guard.reserve_or_raise(
        policy=fallback_policy, estimated_tokens=100, estimated_micro_usd=500
    )
    assert h1.degraded_fallback is True
    assert (
        await guard.reconcile(handle=h2, actual_micro_usd=100)
        == fallback_policy.monthly_cap_micro_usd
    )

    with pytest.raises(RateLimitExceededError):
        await guard.reserve_or_raise(
            policy=fallback_policy, estimated_tokens=100, estimated_micro_usd=500
        )
