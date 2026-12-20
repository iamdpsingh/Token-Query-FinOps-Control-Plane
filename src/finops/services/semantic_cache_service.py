"""2-Tier tenant-isolated Semantic Cache Service with fail-open CB and single-flight coalescing."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from finops.domain.cache_guard import (
    build_cache_scope_key,
    extract_final_user_prompt,
    extract_slot_signature,
    hash_prompt,
    is_cache_eligible,
    slots_match,
)
from finops.domain.errors import ControlPlaneUnavailableError
from finops.domain.models import CacheControlMode, CacheEntry, CacheStatus, ChatRequest
from finops.ports.interfaces import EmbeddingProvider, SemanticCacheStore


@dataclass(frozen=True, slots=True)
class CacheLookupResult:
    status: CacheStatus
    entry: CacheEntry | None = None
    similarity: float | None = None
    guard_rejected_reason: str | None = None
    embedding: tuple[float, ...] = ()
    scope_key: str = ""
    prompt_sha256: str = ""
    slot_signature: dict[str, tuple[str, ...]] | None = None


@dataclass(slots=True)
class _FlightSlot:
    event: asyncio.Event
    entry: CacheEntry | None = None
    error: BaseException | None = None


class _FailOpenCacheBreaker:
    """Lightweight fail-open circuit breaker protecting hot-path latency from cache outages."""

    def __init__(self, *, failure_threshold: int = 5, cooldown_s: float = 30.0) -> None:
        self._threshold = max(1, failure_threshold)
        self._cooldown_s = max(1.0, cooldown_s)
        self._consecutive_failures = 0
        self._opened_at: float | None = None

    @property
    def is_open(self) -> bool:
        if self._opened_at is None:
            return False
        if (time.monotonic() - self._opened_at) >= self._cooldown_s:
            # Transition to half-open probe
            self._opened_at = None
            return False
        return True

    def record_success(self) -> None:
        self._consecutive_failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= self._threshold:
            self._opened_at = time.monotonic()


class SemanticCacheService:
    """Coordinates L1/L2 tenant-scoped cache, slot guards, fail-open CB, and single-flight locks."""

    def __init__(
        self,
        *,
        store: SemanticCacheStore,
        embedder: EmbeddingProvider,
        default_ttl_s: int = 86_400,
        cb_failure_threshold: int = 5,
        cb_cooldown_s: float = 30.0,
    ) -> None:
        self._store = store
        self._embedder = embedder
        self._default_ttl_s = max(60, default_ttl_s)
        self._breaker = _FailOpenCacheBreaker(
            failure_threshold=cb_failure_threshold,
            cooldown_s=cb_cooldown_s,
        )
        self._in_flight: dict[tuple[str, str, str], _FlightSlot] = {}

    @property
    def circuit_breaker_open(self) -> bool:
        return self._breaker.is_open

    async def lookup(
        self,
        *,
        request: ChatRequest,
        model_policy_id: str,
        similarity_tau: float,
    ) -> CacheLookupResult:
        eligible, bypass_reason = is_cache_eligible(request)
        if not eligible:
            return CacheLookupResult(
                status=CacheStatus.BYPASS_POLICY,
                guard_rejected_reason=bypass_reason,
            )

        prompt_text = extract_final_user_prompt(request)
        scope_key = build_cache_scope_key(request, model_policy_id=model_policy_id)
        prompt_sha256 = hash_prompt(prompt_text)
        slot_sig = extract_slot_signature(prompt_text)

        if self._breaker.is_open:
            return CacheLookupResult(
                status=CacheStatus.BYPASS_DEGRADED,
                scope_key=scope_key,
                prompt_sha256=prompt_sha256,
                slot_signature=slot_sig,
            )

        try:
            exact = await self._store.get_exact(
                tenant_id=request.tenant_id,
                scope_key=scope_key,
                prompt_sha256=prompt_sha256,
            )
            self._breaker.record_success()
            if exact is not None:
                return CacheLookupResult(
                    status=CacheStatus.HIT_L1,
                    entry=exact,
                    similarity=1.0,
                    scope_key=scope_key,
                    prompt_sha256=prompt_sha256,
                    slot_signature=slot_sig,
                )
        except Exception:
            self._breaker.record_failure()
            return CacheLookupResult(
                status=CacheStatus.BYPASS_DEGRADED,
                scope_key=scope_key,
                prompt_sha256=prompt_sha256,
                slot_signature=slot_sig,
            )

        try:
            embedding_list = await self._embedder.embed(prompt_text)
        except ControlPlaneUnavailableError:
            return CacheLookupResult(
                status=CacheStatus.BYPASS_LOADSHED,
                scope_key=scope_key,
                prompt_sha256=prompt_sha256,
                slot_signature=slot_sig,
            )

        embedding = tuple(embedding_list)
        try:
            candidates = await self._store.search_similar(
                tenant_id=request.tenant_id,
                scope_key=scope_key,
                embedding=embedding_list,
                min_similarity=similarity_tau,
                top_k=3,
            )
            self._breaker.record_success()
        except Exception:
            self._breaker.record_failure()
            return CacheLookupResult(
                status=CacheStatus.BYPASS_DEGRADED,
                embedding=embedding,
                scope_key=scope_key,
                prompt_sha256=prompt_sha256,
                slot_signature=slot_sig,
            )

        first_reject_reason: str | None = None
        for candidate in candidates:
            ok, reason = slots_match(slot_sig, candidate.entry.slot_signature)
            if ok:
                return CacheLookupResult(
                    status=CacheStatus.HIT_SEMANTIC,
                    entry=candidate.entry,
                    similarity=candidate.similarity,
                    embedding=embedding,
                    scope_key=scope_key,
                    prompt_sha256=prompt_sha256,
                    slot_signature=slot_sig,
                )
            if first_reject_reason is None:
                first_reject_reason = reason

        return CacheLookupResult(
            status=CacheStatus.MISS,
            guard_rejected_reason=first_reject_reason,
            embedding=embedding,
            scope_key=scope_key,
            prompt_sha256=prompt_sha256,
            slot_signature=slot_sig,
        )

    async def store_entry(
        self,
        *,
        request: ChatRequest,
        lookup_result: CacheLookupResult,
        response_content: str,
        routed_model: str,
        baseline_micro_usd: int,
        ttl_seconds: int | None = None,
    ) -> CacheEntry | None:
        if request.cache_control is CacheControlMode.NO_STORE:
            return None
        if not lookup_result.scope_key or not lookup_result.prompt_sha256:
            return None
        embedding = lookup_result.embedding
        if not embedding:
            prompt_text = extract_final_user_prompt(request)
            embedding = tuple(await self._embedder.embed(prompt_text))

        ttl = ttl_seconds if ttl_seconds is not None else self._default_ttl_s
        entry = CacheEntry(
            entry_id=str(uuid.uuid4()),
            tenant_id=request.tenant_id,
            cache_scope_key=lookup_result.scope_key,
            prompt_sha256=lookup_result.prompt_sha256,
            slot_signature=lookup_result.slot_signature or {},
            embedding=embedding,
            response_content=response_content,
            routed_model=routed_model,
            baseline_micro_usd=baseline_micro_usd,
            expires_at=datetime.now(tz=UTC) + timedelta(seconds=ttl),
        )
        try:
            await self._store.put(entry)
            self._breaker.record_success()
        except Exception:
            self._breaker.record_failure()
            return None
        return entry

    async def coalesce_miss(
        self,
        *,
        request: ChatRequest,
        lookup_result: CacheLookupResult,
        leader_fn: Callable[[], Awaitable[tuple[str, str, int]]],
        wait_timeout_s: float = 10.0,
    ) -> tuple[CacheStatus, CacheEntry]:
        """Single-flight anti-stampede lock: collapses N identical concurrent misses into 1 call."""
        flight_key = (request.tenant_id, lookup_result.scope_key, lookup_result.prompt_sha256)
        existing_slot = self._in_flight.get(flight_key)
        if existing_slot is not None:
            await asyncio.wait_for(existing_slot.event.wait(), timeout=wait_timeout_s)
            if existing_slot.error is not None:
                raise existing_slot.error
            if existing_slot.entry is not None:
                return CacheStatus.HIT_L1, existing_slot.entry

        slot = _FlightSlot(event=asyncio.Event())
        self._in_flight[flight_key] = slot
        try:
            response_content, routed_model, baseline_micro_usd = await leader_fn()
            entry = await self.store_entry(
                request=request,
                lookup_result=lookup_result,
                response_content=response_content,
                routed_model=routed_model,
                baseline_micro_usd=baseline_micro_usd,
            )
            if entry is None:
                entry = CacheEntry(
                    entry_id=str(uuid.uuid4()),
                    tenant_id=request.tenant_id,
                    cache_scope_key=lookup_result.scope_key,
                    prompt_sha256=lookup_result.prompt_sha256,
                    slot_signature=lookup_result.slot_signature or {},
                    embedding=lookup_result.embedding,
                    response_content=response_content,
                    routed_model=routed_model,
                    baseline_micro_usd=baseline_micro_usd,
                    expires_at=datetime.now(tz=UTC) + timedelta(seconds=self._default_ttl_s),
                )
            slot.entry = entry
            return CacheStatus.MISS, entry
        except BaseException as exc:
            slot.error = exc
            raise
        finally:
            slot.event.set()
            self._in_flight.pop(flight_key, None)

    async def purge_tenant(self, tenant_id: str) -> int:
        return await self._store.purge_tenant(tenant_id=tenant_id)
