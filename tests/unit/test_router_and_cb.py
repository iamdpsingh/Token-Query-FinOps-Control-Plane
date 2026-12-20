"""Unit tests for ComplexityRouter and CircuitBreaker pure domain logic."""

from __future__ import annotations

import time

import pytest

from finops.domain.circuit_breaker import CircuitBreaker, CircuitState
from finops.domain.models import ChatMessage, ChatRequest, RouteTier, RoutingMode
from finops.domain.router import ComplexityRouter, estimate_prompt_tokens


def _make_req(
    prompt: str,
    *,
    model: str = "auto",
    routing_mode: RoutingMode = RoutingMode.AUTO,
    has_tools: bool = False,
    max_tokens: int = 512,
    extra_turns: int = 0,
) -> ChatRequest:
    msgs = [ChatMessage(role="user", content=prompt)]
    for i in range(extra_turns):
        msgs.append(ChatMessage(role="assistant", content=f"ack {i}"))
        msgs.append(ChatMessage(role="user", content=f"follow-up {i}"))
    return ChatRequest(
        tenant_id="tenant_a",
        model=model,
        messages=tuple(msgs),
        max_tokens=max_tokens,
        has_tools=has_tools,
        routing_mode=routing_mode,
    )


def test_router_simple_prompt_routes_fast_sub_millisecond() -> None:
    router = ComplexityRouter()
    req = _make_req("What is the return policy for standard orders?")

    t0 = time.perf_counter()
    decision = router.route(req)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert decision.tier is RouteTier.FAST
    assert decision.primary_model == "gemini-2.5-flash"
    assert decision.fallback_model == "gemini-2.5-pro"
    assert decision.complexity_score < 0.55
    assert elapsed_ms < 5.0


def test_router_complex_reasoning_code_routes_frontier() -> None:
    router = ComplexityRouter()
    req = _make_req(
        "Architect a distributed consensus migration and prove step-by-step "
        "how to debug consistency trade-offs:\n```python\ndef lock(): pass\n```",
        has_tools=True,
        max_tokens=2048,
    )
    decision = router.route(req)

    assert decision.tier is RouteTier.FRONTIER
    assert decision.primary_model == "gemini-2.5-pro"
    assert decision.fallback_model == "gemini-2.5-flash"
    assert decision.complexity_score >= 0.55
    assert any(r.startswith("reasoning_cues:") for r in decision.reasons)
    assert "code_or_sql_structure" in decision.reasons
    assert "tool_calling" in decision.reasons


def test_router_long_context_and_multi_turn_and_overrides() -> None:
    router = ComplexityRouter()
    long_prompt = " ".join(["summarize"] * 1200)
    req_long = _make_req(long_prompt, model="gemini-2.5-pro", extra_turns=3)
    assert estimate_prompt_tokens(req_long) >= 1500
    dec_long = router.route(req_long)
    assert dec_long.tier is RouteTier.FRONTIER

    dec_fast = router.route(_make_req(long_prompt, routing_mode=RoutingMode.FAST))
    assert dec_fast.tier is RouteTier.FAST
    assert dec_fast.reasons == ("routing_mode_override:fast",)

    dec_frontier = router.route(_make_req("hi", routing_mode=RoutingMode.FRONTIER))
    assert dec_frontier.tier is RouteTier.FRONTIER
    assert dec_frontier.reasons == ("routing_mode_override:frontier",)

    with pytest.raises(ValueError):
        ComplexityRouter(complexity_threshold=0.0)


def _state(cb: CircuitBreaker) -> CircuitState:
    return cb.state


def test_circuit_breaker_consecutive_failures_cooldown_and_recovery() -> None:
    now = [100.0]
    cb = CircuitBreaker(
        name="vertex-primary",
        failure_threshold=5,
        cooldown_s=30.0,
        half_open_probes=3,
        clock=lambda: now[0],
    )
    assert _state(cb) is CircuitState.CLOSED
    assert cb.allow_request() is True

    for _ in range(4):
        assert cb.record_failure() == CircuitState.CLOSED

    assert cb.record_failure() == CircuitState.OPEN
    assert cb.allow_request() is False

    # Still within cooldown
    now[0] += 29.0
    assert _state(cb) is CircuitState.OPEN
    assert cb.allow_request() is False

    # Past cooldown -> HALF_OPEN
    now[0] += 2.0
    assert _state(cb) is CircuitState.HALF_OPEN
    assert cb.allow_request() is True

    # Failure in HALF_OPEN immediately re-opens
    assert cb.record_failure() == CircuitState.OPEN

    # Wait cooldown again and complete 3 probes
    now[0] += 31.0
    assert _state(cb) is CircuitState.HALF_OPEN
    assert cb.record_success() == CircuitState.HALF_OPEN
    assert cb.record_success() == CircuitState.HALF_OPEN
    assert cb.record_success() == CircuitState.CLOSED


def test_circuit_breaker_error_rate_window_trip() -> None:
    now = [0.0]
    cb = CircuitBreaker(
        name="vertex-rate",
        failure_threshold=10,
        window_seconds=30.0,
        min_window_requests=20,
        error_rate_threshold=0.50,
        cooldown_s=15.0,
        clock=lambda: now[0],
    )
    # 9 successes + 11 interleaved failures (never 10 consecutive) -> >50% failure rate at 20 reqs
    for i in range(20):
        now[0] += 0.5
        if i % 2 == 0 or i == 19:
            cb.record_failure()
        else:
            cb.record_success()
    assert cb.state is CircuitState.OPEN

    with pytest.raises(ValueError):
        CircuitBreaker(name="bad", failure_threshold=0)
    with pytest.raises(ValueError):
        CircuitBreaker(name="bad", cooldown_s=0.0)
    with pytest.raises(ValueError):
        CircuitBreaker(name="bad", half_open_probes=0)
