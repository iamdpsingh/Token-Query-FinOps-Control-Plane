"""Budget and rate-limit orchestration service with per-tenant degraded-mode policies."""

from __future__ import annotations

import math
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from finops.domain.errors import (
    BudgetExceededError,
    ControlPlaneUnavailableError,
    RateLimitExceededError,
)
from finops.domain.models import (
    BudgetReservation,
    DegradedBudgetMode,
    TenantPolicy,
    micro_usd_to_usd_str,
)
from finops.ports.interfaces import BudgetRateLimiter


@dataclass(frozen=True, slots=True)
class ReservationHandle:
    reservation: BudgetReservation
    month_key: str
    degraded_fallback: bool = False


class BudgetGuardService:
    """Enforces atomic Reserve-Execute-Reconcile caps and Redis-outage degraded policies."""

    def __init__(
        self,
        *,
        limiter: BudgetRateLimiter,
        default_lease_ttl_s: int = 120,
        local_fallback_ratio: float = 0.20,
    ) -> None:
        self._limiter = limiter
        self._default_lease_ttl_s = max(10, default_lease_ttl_s)
        self._local_fallback_ratio = local_fallback_ratio
        self._fallback_rpm: dict[tuple[str, int], int] = {}

    async def reserve_or_raise(
        self,
        *,
        policy: TenantPolicy,
        estimated_tokens: int,
        estimated_micro_usd: int,
        month_key: str | None = None,
    ) -> ReservationHandle:
        effective_month = (
            month_key if month_key is not None else datetime.now(tz=UTC).strftime("%Y-%m")
        )
        reservation_id = f"res_{uuid.uuid4().hex}"
        try:
            rl_decision, reservation = await self._limiter.check_and_reserve(
                tenant_id=policy.tenant_id,
                reservation_id=reservation_id,
                month_key=effective_month,
                rpm_limit=policy.rpm_limit,
                tpm_limit=policy.tpm_limit,
                estimated_tokens=estimated_tokens,
                estimated_micro_usd=estimated_micro_usd,
                monthly_cap_micro_usd=policy.monthly_cap_micro_usd,
                lease_ttl_s=self._default_lease_ttl_s,
            )
        except ControlPlaneUnavailableError:
            if policy.degraded_budget_mode is DegradedBudgetMode.FAIL_CLOSED:
                raise
            return self._reserve_local_fallback(
                policy=policy,
                reservation_id=reservation_id,
                month_key=effective_month,
                estimated_micro_usd=estimated_micro_usd,
            )

        if not rl_decision.allowed:
            raise RateLimitExceededError(
                f"Rate limit exceeded for tenant '{policy.tenant_id}'.",
                retry_after_s=rl_decision.retry_after_s,
                details={
                    "tenant_id": policy.tenant_id,
                    "rpm_remaining": rl_decision.rpm_remaining,
                    "tpm_remaining": rl_decision.tpm_remaining,
                },
            )

        if reservation is None:
            raise BudgetExceededError(
                (
                    f"Monthly budget cap of ${micro_usd_to_usd_str(policy.monthly_cap_micro_usd)} "
                    f"reached for tenant '{policy.tenant_id}'."
                ),
                details={
                    "tenant_id": policy.tenant_id,
                    "monthly_cap_usd": micro_usd_to_usd_str(policy.monthly_cap_micro_usd),
                },
            )

        return ReservationHandle(reservation=reservation, month_key=effective_month)

    async def reconcile(
        self,
        *,
        handle: ReservationHandle,
        actual_micro_usd: int,
    ) -> int:
        if handle.degraded_fallback:
            return handle.reservation.remaining_micro_usd
        return await self._limiter.reconcile(
            tenant_id=handle.reservation.tenant_id,
            reservation_id=handle.reservation.reservation_id,
            month_key=handle.month_key,
            reserved_micro_usd=handle.reservation.reserved_micro_usd,
            actual_micro_usd=actual_micro_usd,
        )

    def _reserve_local_fallback(
        self,
        *,
        policy: TenantPolicy,
        reservation_id: str,
        month_key: str,
        estimated_micro_usd: int,
    ) -> ReservationHandle:
        bucket = int(time.time() // 60)
        fallback_limit = max(1, math.floor(policy.rpm_limit * self._local_fallback_ratio))
        key = (policy.tenant_id, bucket)
        used = self._fallback_rpm.get(key, 0)
        if used >= fallback_limit:
            raise RateLimitExceededError(
                f"Degraded local fallback rate limit reached for tenant '{policy.tenant_id}'.",
                retry_after_s=10,
                details={"degraded_mode": "local_fallback", "fallback_rpm_limit": fallback_limit},
            )
        self._fallback_rpm[key] = used + 1
        return ReservationHandle(
            reservation=BudgetReservation(
                reservation_id=reservation_id,
                tenant_id=policy.tenant_id,
                reserved_micro_usd=estimated_micro_usd,
                remaining_micro_usd=policy.monthly_cap_micro_usd,
            ),
            month_key=month_key,
            degraded_fallback=True,
        )
