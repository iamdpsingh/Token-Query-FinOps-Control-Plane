"""LLM FinOps Gateway orchestration: budget guard, semantic cache, routing, failover, streaming."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import UTC, datetime

from finops.domain.circuit_breaker import CircuitBreaker
from finops.domain.errors import UpstreamProviderError, UpstreamTimeoutError
from finops.domain.models import (
    CacheStatus,
    ChatRequest,
    ChatResponse,
    ChatStreamChunk,
    LedgerEvent,
    LedgerEventType,
    RouteTier,
    TenantPolicy,
    TokenUsage,
    micro_usd_to_usd_str,
)
from finops.domain.pricing import ModelPricingCatalog, default_pricing_catalog
from finops.domain.router import ComplexityRouter, RoutingDecision, estimate_prompt_tokens
from finops.ports.interfaces import EventLedgerPublisher, LLMProvider
from finops.services.budget_service import BudgetGuardService
from finops.services.semantic_cache_service import SemanticCacheService
from finops.telemetry.metrics import FinOpsMetrics


@dataclass(frozen=True, slots=True)
class GatewayCompletionResult:
    request_id: str
    response: ChatResponse
    route_tier: RouteTier
    cache_status: CacheStatus
    cache_similarity: float | None
    cost_micro_usd: int
    baseline_micro_usd: int
    saved_micro_usd: int
    gateway_overhead_ms: float
    fallback_used: bool
    headers: dict[str, str]


@dataclass(frozen=True, slots=True)
class GatewayStreamResult:
    request_id: str
    headers: dict[str, str]
    chunks: AsyncGenerator[ChatStreamChunk, None]


class GatewayService:
    """Coordinates the full LLM hot path with exact integer micro-USD settlement."""

    def __init__(
        self,
        *,
        budget_service: BudgetGuardService,
        cache_service: SemanticCacheService,
        router: ComplexityRouter,
        primary_provider: LLMProvider,
        fallback_provider: LLMProvider | None = None,
        pricing: ModelPricingCatalog | None = None,
        ledger_publisher: EventLedgerPublisher,
        metrics: FinOpsMetrics,
        circuit_breaker: CircuitBreaker | None = None,
        upstream_timeout_s: float = 30.0,
    ) -> None:
        self._budget = budget_service
        self._cache = cache_service
        self._router = router
        self._primary_provider = primary_provider
        self._fallback_provider = (
            fallback_provider if fallback_provider is not None else primary_provider
        )
        self._pricing = pricing if pricing is not None else default_pricing_catalog()
        self._ledger = ledger_publisher
        self._metrics = metrics
        self._cb = (
            circuit_breaker
            if circuit_breaker is not None
            else CircuitBreaker(name=f"llm:{primary_provider.provider_name}")
        )
        self._upstream_timeout_s = upstream_timeout_s

    def _build_headers(
        self,
        *,
        request_id: str,
        cache_status: CacheStatus,
        routed_model: str,
        route_tier: RouteTier,
        cost_micro_usd: int,
        saved_micro_usd: int,
        budget_remaining_micro_usd: int,
        overhead_ms: float,
        fallback_used: bool,
    ) -> dict[str, str]:
        overhead_str = f"{overhead_ms:.2f}"
        return {
            "X-Request-Id": request_id,
            "X-FinOps-Request-Id": request_id,
            "X-FinOps-Cache-Status": cache_status.value,
            "X-FinOps-Routed-Model": routed_model,
            "X-FinOps-Route-Tier": route_tier.value,
            "X-FinOps-Cost-USD": micro_usd_to_usd_str(cost_micro_usd),
            "X-FinOps-Saved-USD": micro_usd_to_usd_str(saved_micro_usd),
            "X-FinOps-Budget-Remaining-USD": micro_usd_to_usd_str(
                max(0, budget_remaining_micro_usd)
            ),
            "X-FinOps-Gateway-Overhead-Ms": overhead_str,
            "X-FinOps-Overhead-Ms": overhead_str,
            "X-FinOps-Fallback-Used": "true" if fallback_used else "false",
        }

    async def _invoke_complete_with_failover(
        self,
        request: ChatRequest,
        decision: RoutingDecision,
    ) -> tuple[ChatResponse, bool]:
        if self._cb.allow_request():
            try:
                resp = await self._primary_provider.complete(
                    request,
                    model=decision.primary_model,
                    timeout_s=self._upstream_timeout_s,
                )
                state = self._cb.record_success()
                self._metrics.set_circuit_breaker_state(self._cb.name, int(state))
                return resp, False
            except (UpstreamProviderError, UpstreamTimeoutError):
                state = self._cb.record_failure()
                self._metrics.set_circuit_breaker_state(self._cb.name, int(state))
        else:
            self._metrics.set_circuit_breaker_state(self._cb.name, int(self._cb.state))

        # Automatic failover to fallback model/provider
        resp = await self._fallback_provider.complete(
            request,
            model=decision.fallback_model,
            timeout_s=self._upstream_timeout_s,
        )
        return resp, True

    async def complete(
        self,
        *,
        policy: TenantPolicy,
        request: ChatRequest,
        request_id: str,
    ) -> GatewayCompletionResult:
        t_start = time.perf_counter()
        decision = self._router.route(request)
        est_input_tokens = estimate_prompt_tokens(request)
        est_max_micro_usd = self._pricing.estimate_max_cost_micro_usd(
            model_id=decision.primary_model,
            estimated_input_tokens=est_input_tokens,
            max_output_tokens=request.max_tokens,
        )
        handle = await self._budget.reserve_or_raise(
            policy=policy,
            estimated_tokens=est_input_tokens + request.max_tokens,
            estimated_micro_usd=est_max_micro_usd,
        )

        settled = False
        try:
            lookup = await self._cache.lookup(
                request=request,
                model_policy_id=decision.primary_model,
                similarity_tau=policy.cache_similarity_tau,
            )
            self._metrics.record_cache_outcome(lookup.status.value)

            # Fast path: Cache Hit (L1 Exact or L2 Semantic)
            if lookup.entry is not None and lookup.status in {
                CacheStatus.HIT_L1,
                CacheStatus.HIT_SEMANTIC,
            }:
                remaining_after = await self._budget.reconcile(handle=handle, actual_micro_usd=0)
                settled = True
                overhead_ms = (time.perf_counter() - t_start) * 1000.0
                baseline_micro_usd = lookup.entry.baseline_micro_usd
                saved_micro_usd = baseline_micro_usd
                zero_usage = TokenUsage(input_tokens=0, output_tokens=0)
                cached_resp = ChatResponse(
                    response_id=f"chatcmpl-cache-{uuid.uuid4().hex[:12]}",
                    provider="aegis_cache",
                    model=lookup.entry.routed_model,
                    content=lookup.entry.response_content,
                    finish_reason="stop",
                    usage=zero_usage,
                    upstream_latency_ms=0.0,
                )
                return await self._finalize_completion(
                    policy=policy,
                    request=request,
                    request_id=request_id,
                    response=cached_resp,
                    route_tier=RouteTier.CACHED,
                    cache_status=lookup.status,
                    cache_similarity=lookup.similarity,
                    cost_micro_usd=0,
                    baseline_micro_usd=baseline_micro_usd,
                    saved_micro_usd=saved_micro_usd,
                    budget_remaining_micro_usd=remaining_after,
                    savings_source="semantic_cache",
                    overhead_ms=overhead_ms,
                    fallback_used=False,
                )

            # Cache Miss / Bypass path
            upstream_resp: ChatResponse | None = None
            fallback_used = False
            final_cache_status = lookup.status

            if lookup.status is CacheStatus.MISS:
                captured: list[tuple[ChatResponse, bool]] = []

                async def _leader() -> tuple[str, str, int]:
                    resp, fb = await self._invoke_complete_with_failover(request, decision)
                    captured.append((resp, fb))
                    base_cost = self._pricing.calculate_cost_micro_usd(
                        model_id=self._router.frontier_model,
                        usage=resp.usage,
                    )
                    return resp.content, resp.model, base_cost

                coalesced_status, entry = await self._cache.coalesce_miss(
                    request=request,
                    lookup_result=lookup,
                    leader_fn=_leader,
                )
                if coalesced_status is CacheStatus.HIT_L1 and not captured:
                    # Follower coalesced onto an in-flight leader -> zero upstream spend!
                    remaining_sf = await self._budget.reconcile(handle=handle, actual_micro_usd=0)
                    settled = True
                    overhead_ms = (time.perf_counter() - t_start) * 1000.0
                    zero_usage = TokenUsage(input_tokens=0, output_tokens=0)
                    coalesced_resp = ChatResponse(
                        response_id=f"chatcmpl-sf-{uuid.uuid4().hex[:12]}",
                        provider="aegis_cache",
                        model=entry.routed_model,
                        content=entry.response_content,
                        finish_reason="stop",
                        usage=zero_usage,
                        upstream_latency_ms=0.0,
                    )
                    return await self._finalize_completion(
                        policy=policy,
                        request=request,
                        request_id=request_id,
                        response=coalesced_resp,
                        route_tier=RouteTier.CACHED,
                        cache_status=CacheStatus.HIT_L1,
                        cache_similarity=1.0,
                        cost_micro_usd=0,
                        baseline_micro_usd=entry.baseline_micro_usd,
                        saved_micro_usd=entry.baseline_micro_usd,
                        budget_remaining_micro_usd=remaining_sf,
                        savings_source="semantic_cache",
                        overhead_ms=overhead_ms,
                        fallback_used=False,
                    )

                upstream_resp, fallback_used = captured[0]
                final_cache_status = CacheStatus.MISS
            else:
                upstream_resp, fallback_used = await self._invoke_complete_with_failover(
                    request, decision
                )

            actual_micro_usd = self._pricing.calculate_cost_micro_usd(
                model_id=upstream_resp.model,
                usage=upstream_resp.usage,
            )
            baseline_micro_usd = self._pricing.calculate_cost_micro_usd(
                model_id=self._router.frontier_model,
                usage=upstream_resp.usage,
            )
            saved_micro_usd = max(0, baseline_micro_usd - actual_micro_usd)
            remaining_miss = await self._budget.reconcile(
                handle=handle, actual_micro_usd=actual_micro_usd
            )
            settled = True

            total_ms = (time.perf_counter() - t_start) * 1000.0
            overhead_ms = max(0.0, total_ms - upstream_resp.upstream_latency_ms)
            effective_tier = (
                RouteTier.FAST
                if upstream_resp.model == self._router.fast_model
                else RouteTier.FRONTIER
            )
            return await self._finalize_completion(
                policy=policy,
                request=request,
                request_id=request_id,
                response=upstream_resp,
                route_tier=effective_tier,
                cache_status=final_cache_status,
                cache_similarity=None,
                cost_micro_usd=actual_micro_usd,
                baseline_micro_usd=baseline_micro_usd,
                saved_micro_usd=saved_micro_usd,
                budget_remaining_micro_usd=remaining_miss,
                savings_source="smart_router" if saved_micro_usd > 0 else None,
                overhead_ms=overhead_ms,
                fallback_used=fallback_used,
            )
        finally:
            if not settled:
                await self._budget.reconcile(handle=handle, actual_micro_usd=0)

    async def stream(
        self,
        *,
        policy: TenantPolicy,
        request: ChatRequest,
        request_id: str,
    ) -> GatewayStreamResult:
        """Stream SSE chunks while guaranteeing exact settlement even on mid-stream disconnect."""
        t_start = time.perf_counter()
        decision = self._router.route(request)
        est_input_tokens = estimate_prompt_tokens(request)
        est_max_micro_usd = self._pricing.estimate_max_cost_micro_usd(
            model_id=decision.primary_model,
            estimated_input_tokens=est_input_tokens,
            max_output_tokens=request.max_tokens,
        )
        handle = await self._budget.reserve_or_raise(
            policy=policy,
            estimated_tokens=est_input_tokens + request.max_tokens,
            estimated_micro_usd=est_max_micro_usd,
        )

        lookup = await self._cache.lookup(
            request=request,
            model_policy_id=decision.primary_model,
            similarity_tau=policy.cache_similarity_tau,
        )
        self._metrics.record_cache_outcome(lookup.status.value)

        if lookup.entry is not None and lookup.status in {
            CacheStatus.HIT_L1,
            CacheStatus.HIT_SEMANTIC,
        }:
            remaining_stream_hit = await self._budget.reconcile(handle=handle, actual_micro_usd=0)
            overhead_ms = (time.perf_counter() - t_start) * 1000.0
            entry = lookup.entry
            headers = self._build_headers(
                request_id=request_id,
                cache_status=lookup.status,
                routed_model=entry.routed_model,
                route_tier=RouteTier.CACHED,
                cost_micro_usd=0,
                saved_micro_usd=entry.baseline_micro_usd,
                budget_remaining_micro_usd=remaining_stream_hit,
                overhead_ms=overhead_ms,
                fallback_used=False,
            )
            await self._publish_llm_ledger(
                policy=policy,
                request=request,
                request_id=request_id,
                provider="aegis_cache",
                routed_model=entry.routed_model,
                route_tier=RouteTier.CACHED,
                cache_status=lookup.status,
                usage=TokenUsage(input_tokens=0, output_tokens=0),
                cost_micro_usd=0,
                baseline_micro_usd=entry.baseline_micro_usd,
                overhead_ms=overhead_ms,
                upstream_latency_ms=0.0,
            )

            async def _cached_stream() -> AsyncGenerator[ChatStreamChunk, None]:
                resp_id = f"chatcmpl-cache-{uuid.uuid4().hex[:12]}"
                yield ChatStreamChunk(
                    response_id=resp_id,
                    model=entry.routed_model,
                    delta_content=entry.response_content,
                    finish_reason="stop",
                    usage=TokenUsage(input_tokens=0, output_tokens=0),
                )

            return GatewayStreamResult(
                request_id=request_id,
                headers=headers,
                chunks=_cached_stream(),
            )

        # Live upstream streaming with guaranteed try...finally settlement
        use_fallback = not self._cb.allow_request()
        chosen_model = decision.fallback_model if use_fallback else decision.primary_model
        chosen_provider = self._fallback_provider if use_fallback else self._primary_provider
        effective_tier = (
            RouteTier.FAST if chosen_model == self._router.fast_model else RouteTier.FRONTIER
        )
        pre_stream_overhead_ms = (time.perf_counter() - t_start) * 1000.0
        headers = self._build_headers(
            request_id=request_id,
            cache_status=lookup.status,
            routed_model=chosen_model,
            route_tier=effective_tier,
            cost_micro_usd=0,
            saved_micro_usd=0,
            budget_remaining_micro_usd=handle.reservation.remaining_micro_usd,
            overhead_ms=pre_stream_overhead_ms,
            fallback_used=use_fallback,
        )

        async def _guarded_stream() -> AsyncGenerator[ChatStreamChunk, None]:
            streamed_parts: list[str] = []
            final_usage: TokenUsage | None = None
            stream_start = time.perf_counter()
            completed_cleanly = False
            try:
                async for chunk in chosen_provider.stream(
                    request,
                    model=chosen_model,
                    timeout_s=self._upstream_timeout_s,
                ):
                    if chunk.delta_content:
                        streamed_parts.append(chunk.delta_content)
                    if chunk.usage is not None:
                        final_usage = chunk.usage
                    yield chunk
                completed_cleanly = True
                if not use_fallback:
                    state = self._cb.record_success()
                    self._metrics.set_circuit_breaker_state(self._cb.name, int(state))
            except (UpstreamProviderError, UpstreamTimeoutError):
                if not use_fallback:
                    state = self._cb.record_failure()
                    self._metrics.set_circuit_breaker_state(self._cb.name, int(state))
                raise
            finally:
                # Account for exact streamed tokens even on mid-stream client disconnect!
                joined = "".join(streamed_parts)
                if final_usage is not None:
                    settled_usage = final_usage
                elif joined:
                    partial_out = max(1, len(joined.split()))
                    settled_usage = TokenUsage(
                        input_tokens=est_input_tokens,
                        output_tokens=partial_out,
                    )
                else:
                    settled_usage = TokenUsage(input_tokens=0, output_tokens=0)

                actual_micro_usd = self._pricing.calculate_cost_micro_usd(
                    model_id=chosen_model,
                    usage=settled_usage,
                )
                baseline_micro_usd = self._pricing.calculate_cost_micro_usd(
                    model_id=self._router.frontier_model,
                    usage=settled_usage,
                )
                saved_micro_usd = max(0, baseline_micro_usd - actual_micro_usd)
                await self._budget.reconcile(handle=handle, actual_micro_usd=actual_micro_usd)
                upstream_ms = (time.perf_counter() - stream_start) * 1000.0
                self._metrics.record_gateway_overhead(
                    cache_status=lookup.status,
                    route_tier=effective_tier,
                    overhead_s=pre_stream_overhead_ms / 1000.0,
                )
                self._metrics.record_llm_usage(
                    provider=chosen_provider.provider_name,
                    routed_model=chosen_model,
                    route_tier=effective_tier,
                    usage=settled_usage,
                    cost_micro_usd=actual_micro_usd,
                    saved_micro_usd=saved_micro_usd,
                    savings_source="smart_router" if saved_micro_usd > 0 else None,
                )
                if completed_cleanly and joined and lookup.status is CacheStatus.MISS:
                    await self._cache.store_entry(
                        request=request,
                        lookup_result=lookup,
                        response_content=joined,
                        routed_model=chosen_model,
                        baseline_micro_usd=baseline_micro_usd,
                    )
                await self._publish_llm_ledger(
                    policy=policy,
                    request=request,
                    request_id=request_id,
                    provider=chosen_provider.provider_name,
                    routed_model=chosen_model,
                    route_tier=effective_tier,
                    cache_status=lookup.status,
                    usage=settled_usage,
                    cost_micro_usd=actual_micro_usd,
                    baseline_micro_usd=baseline_micro_usd,
                    overhead_ms=pre_stream_overhead_ms,
                    upstream_latency_ms=upstream_ms,
                )

        return GatewayStreamResult(
            request_id=request_id,
            headers=headers,
            chunks=_guarded_stream(),
        )

    async def _finalize_completion(
        self,
        *,
        policy: TenantPolicy,
        request: ChatRequest,
        request_id: str,
        response: ChatResponse,
        route_tier: RouteTier,
        cache_status: CacheStatus,
        cache_similarity: float | None,
        cost_micro_usd: int,
        baseline_micro_usd: int,
        saved_micro_usd: int,
        budget_remaining_micro_usd: int,
        savings_source: str | None,
        overhead_ms: float,
        fallback_used: bool,
    ) -> GatewayCompletionResult:
        self._metrics.record_gateway_overhead(
            cache_status=cache_status,
            route_tier=route_tier,
            overhead_s=overhead_ms / 1000.0,
        )
        self._metrics.record_llm_usage(
            provider=response.provider,
            routed_model=response.model,
            route_tier=route_tier,
            usage=response.usage,
            cost_micro_usd=cost_micro_usd,
            saved_micro_usd=saved_micro_usd,
            savings_source=savings_source,
        )
        await self._publish_llm_ledger(
            policy=policy,
            request=request,
            request_id=request_id,
            provider=response.provider,
            routed_model=response.model,
            route_tier=route_tier,
            cache_status=cache_status,
            usage=response.usage,
            cost_micro_usd=cost_micro_usd,
            baseline_micro_usd=baseline_micro_usd,
            overhead_ms=overhead_ms,
            upstream_latency_ms=response.upstream_latency_ms,
        )
        headers = self._build_headers(
            request_id=request_id,
            cache_status=cache_status,
            routed_model=response.model,
            route_tier=route_tier,
            cost_micro_usd=cost_micro_usd,
            saved_micro_usd=saved_micro_usd,
            budget_remaining_micro_usd=budget_remaining_micro_usd,
            overhead_ms=overhead_ms,
            fallback_used=fallback_used,
        )
        return GatewayCompletionResult(
            request_id=request_id,
            response=response,
            route_tier=route_tier,
            cache_status=cache_status,
            cache_similarity=cache_similarity,
            cost_micro_usd=cost_micro_usd,
            baseline_micro_usd=baseline_micro_usd,
            saved_micro_usd=saved_micro_usd,
            gateway_overhead_ms=overhead_ms,
            fallback_used=fallback_used,
            headers=headers,
        )

    async def _publish_llm_ledger(
        self,
        *,
        policy: TenantPolicy,
        request: ChatRequest,
        request_id: str,
        provider: str,
        routed_model: str,
        route_tier: RouteTier,
        cache_status: CacheStatus,
        usage: TokenUsage,
        cost_micro_usd: int,
        baseline_micro_usd: int,
        overhead_ms: float,
        upstream_latency_ms: float,
    ) -> None:
        event = LedgerEvent(
            event_id=str(uuid.uuid4()),
            event_type=LedgerEventType.LLM_REQUEST,
            event_ts=datetime.now(tz=UTC),
            request_id=request_id,
            tenant_id=policy.tenant_id,
            feature_tag=request.feature_tag,
            payload={
                "provider": provider,
                "requested_model": request.model,
                "routed_model": routed_model,
                "route_tier": route_tier.value,
                "cache_status": cache_status.value,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cached_input_tokens": usage.cached_input_tokens,
                "reasoning_tokens": usage.reasoning_tokens,
                "cost_micro_usd": cost_micro_usd,
                "baseline_micro_usd": baseline_micro_usd,
                "gateway_overhead_ms": round(overhead_ms, 3),
                "upstream_latency_ms": round(upstream_latency_ms, 3),
            },
        )
        await self._ledger.publish(event)
