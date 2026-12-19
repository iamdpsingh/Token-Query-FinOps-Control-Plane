"""Atomic Redis Lua and in-memory Reserve-Execute-Reconcile budget + sliding-window limiters."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from redis.asyncio import Redis
from redis.exceptions import RedisError

from finops.domain.errors import ControlPlaneUnavailableError
from finops.domain.models import BudgetReservation, RateLimitDecision

_LUA_DIR = Path(__file__).parent / "lua"
RESERVE_LUA_PATH = _LUA_DIR / "budget_reserve.lua"
RECONCILE_LUA_PATH = _LUA_DIR / "budget_reconcile.lua"


def _window_keys(tenant_id: str, now_s: float) -> tuple[int, float, list[str]]:
    minute_bucket = int(now_s // 60)
    elapsed_frac = (now_s % 60.0) / 60.0
    keys = [
        f"rl:{tenant_id}:rpm:{minute_bucket}",
        f"rl:{tenant_id}:rpm:{minute_bucket - 1}",
        f"rl:{tenant_id}:tpm:{minute_bucket}",
        f"rl:{tenant_id}:tpm:{minute_bucket - 1}",
    ]
    return minute_bucket, elapsed_frac, keys


class RedisLuaBudgetLimiter:
    """Production Redis 7 / Memorystore atomic Lua implementation of BudgetRateLimiter."""

    def __init__(self, redis_client: Redis) -> None:
        self._redis = redis_client
        self._reserve_script = RESERVE_LUA_PATH.read_text(encoding="utf-8")
        self._reconcile_script = RECONCILE_LUA_PATH.read_text(encoding="utf-8")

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
        now_s = time.time()
        _, elapsed_frac, rl_keys = _window_keys(tenant_id, now_s)
        budget_key = f"budget:{tenant_id}:{month_key}"
        leases_key = f"budget_leases:{tenant_id}:{month_key}"
        keys = [*rl_keys, budget_key, leases_key]
        args = [
            str(int(now_s)),
            f"{elapsed_frac:.6f}",
            str(rpm_limit),
            str(tpm_limit),
            str(max(0, estimated_tokens)),
            reservation_id,
            str(max(0, estimated_micro_usd)),
            str(max(0, monthly_cap_micro_usd)),
            str(max(1, lease_ttl_s)),
        ]
        try:
            raw_result = await cast(
                Awaitable[list[Any]],
                self._redis.eval(
                    self._reserve_script,
                    len(keys),
                    *keys,
                    *args,
                ),
            )
            raw: list[Any] = list(raw_result)
        except RedisError as exc:
            raise ControlPlaneUnavailableError(
                "Budget store (Redis) unavailable during reservation.",
                details={"tenant_id": tenant_id},
            ) from exc

        allowed_flag = int(raw[0])
        status = raw[1].decode("utf-8") if isinstance(raw[1], bytes) else str(raw[1])
        rpm_rem = int(raw[2])
        tpm_rem = int(raw[3])
        retry_after = int(raw[4])
        remaining_micro = int(raw[5])

        if status == "RATE_LIMITED":
            return (
                RateLimitDecision(
                    allowed=False,
                    rpm_remaining=rpm_rem,
                    tpm_remaining=tpm_rem,
                    retry_after_s=max(1, retry_after),
                ),
                None,
            )
        if allowed_flag == 0:
            return (
                RateLimitDecision(allowed=True, rpm_remaining=rpm_rem, tpm_remaining=tpm_rem),
                None,
            )
        return (
            RateLimitDecision(allowed=True, rpm_remaining=rpm_rem, tpm_remaining=tpm_rem),
            BudgetReservation(
                reservation_id=reservation_id,
                tenant_id=tenant_id,
                reserved_micro_usd=estimated_micro_usd,
                remaining_micro_usd=remaining_micro,
            ),
        )

    async def reconcile(
        self,
        *,
        tenant_id: str,
        reservation_id: str,
        month_key: str,
        reserved_micro_usd: int,
        actual_micro_usd: int,
        monthly_cap_micro_usd: int = 0,
    ) -> int:
        budget_key = f"budget:{tenant_id}:{month_key}"
        leases_key = f"budget_leases:{tenant_id}:{month_key}"
        try:
            remaining = await cast(
                Awaitable[int],
                self._redis.eval(
                    self._reconcile_script,
                    2,
                    budget_key,
                    leases_key,
                    reservation_id,
                    str(max(0, reserved_micro_usd)),
                    str(max(0, actual_micro_usd)),
                    str(max(0, monthly_cap_micro_usd)),
                ),
            )
        except RedisError as exc:
            raise ControlPlaneUnavailableError(
                "Budget store (Redis) unavailable during reconciliation.",
                details={"tenant_id": tenant_id, "reservation_id": reservation_id},
            ) from exc
        return int(remaining)


@dataclass(slots=True)
class _Lease:
    amount_micro_usd: int
    expires_at_s: float


class InMemoryAtomicBudgetLimiter:
    """Atomic asyncio-locked mirror of RedisLuaBudgetLimiter for offline testing & local demos."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._rpm: dict[tuple[str, int], int] = {}
        self._tpm: dict[tuple[str, int], int] = {}
        self._spent: dict[tuple[str, str], int] = {}
        self._reserved: dict[tuple[str, str], int] = {}
        self._leases: dict[tuple[str, str], dict[str, _Lease]] = {}
        self._caps: dict[tuple[str, str], int] = {}
        self._now_override: float | None = None

    def set_clock_for_test(self, now_s: float | None) -> None:
        self._now_override = now_s

    def _now(self) -> float:
        return self._now_override if self._now_override is not None else time.time()

    def get_settled_spend_micro_usd(self, tenant_id: str, month_key: str) -> int:
        return self._spent.get((tenant_id, month_key), 0)

    def get_reserved_micro_usd(self, tenant_id: str, month_key: str) -> int:
        return self._reserved.get((tenant_id, month_key), 0)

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
        async with self._lock:
            now_s = self._now()
            bucket = int(now_s // 60)
            elapsed_frac = (now_s % 60.0) / 60.0
            prev_weight = 1.0 - elapsed_frac

            rpm_curr = self._rpm.get((tenant_id, bucket), 0)
            rpm_prev = self._rpm.get((tenant_id, bucket - 1), 0)
            eff_rpm = rpm_curr + rpm_prev * prev_weight

            tpm_curr = self._tpm.get((tenant_id, bucket), 0)
            tpm_prev = self._tpm.get((tenant_id, bucket - 1), 0)
            eff_tpm = tpm_curr + tpm_prev * prev_weight

            if (eff_rpm + 1) > rpm_limit or (eff_tpm + estimated_tokens) > tpm_limit:
                retry_after = max(1, math.ceil((1.0 - elapsed_frac) * 60))
                return (
                    RateLimitDecision(
                        allowed=False,
                        rpm_remaining=max(0, math.floor(rpm_limit - eff_rpm)),
                        tpm_remaining=max(0, math.floor(tpm_limit - eff_tpm)),
                        retry_after_s=retry_after,
                    ),
                    None,
                )

            scope = (tenant_id, month_key)
            self._caps[scope] = monthly_cap_micro_usd
            leases = self._leases.setdefault(scope, {})
            expired_ids = [lid for lid, lease in leases.items() if lease.expires_at_s <= now_s]
            reclaimed = sum(leases.pop(lid).amount_micro_usd for lid in expired_ids)

            spent = self._spent.get(scope, 0)
            reserved = max(0, self._reserved.get(scope, 0) - reclaimed)
            self._reserved[scope] = reserved

            if (spent + reserved + estimated_micro_usd) > monthly_cap_micro_usd:
                return (
                    RateLimitDecision(
                        allowed=True,
                        rpm_remaining=max(0, math.floor(rpm_limit - eff_rpm)),
                        tpm_remaining=max(0, math.floor(tpm_limit - eff_tpm)),
                    ),
                    None,
                )

            self._rpm[(tenant_id, bucket)] = rpm_curr + 1
            self._tpm[(tenant_id, bucket)] = tpm_curr + max(0, estimated_tokens)
            new_reserved = reserved + estimated_micro_usd
            self._reserved[scope] = new_reserved
            leases[reservation_id] = _Lease(
                amount_micro_usd=estimated_micro_usd,
                expires_at_s=now_s + max(1, lease_ttl_s),
            )
            remaining = max(0, monthly_cap_micro_usd - spent - new_reserved)
            return (
                RateLimitDecision(
                    allowed=True,
                    rpm_remaining=max(0, math.floor(rpm_limit - (eff_rpm + 1))),
                    tpm_remaining=max(0, math.floor(tpm_limit - (eff_tpm + estimated_tokens))),
                ),
                BudgetReservation(
                    reservation_id=reservation_id,
                    tenant_id=tenant_id,
                    reserved_micro_usd=estimated_micro_usd,
                    remaining_micro_usd=remaining,
                ),
            )

    async def reconcile(
        self,
        *,
        tenant_id: str,
        reservation_id: str,
        month_key: str,
        reserved_micro_usd: int,
        actual_micro_usd: int,
    ) -> int:
        async with self._lock:
            scope = (tenant_id, month_key)
            leases = self._leases.setdefault(scope, {})
            lease = leases.pop(reservation_id, None)
            spent = self._spent.get(scope, 0)
            reserved = self._reserved.get(scope, 0)
            cap = self._caps.get(scope, 0)

            if lease is None:
                return max(0, cap - spent - reserved)

            new_reserved = max(0, reserved - lease.amount_micro_usd)
            new_spent = spent + max(0, actual_micro_usd)
            self._reserved[scope] = new_reserved
            self._spent[scope] = new_spent
            return max(0, cap - new_spent - new_reserved)
