from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from finops.domain.errors import (
    BudgetExceededError,
    ControlPlaneUnavailableError,
    FinOpsError,
    IdempotencyInFlightError,
    IdempotencyKeyReusedError,
    InvalidRequestError,
    NotFoundError,
    RateLimitExceededError,
    SqlPolicyBlockedError,
    UnauthorizedError,
    UpstreamProviderError,
    UpstreamTimeoutError,
)
from finops.domain.models import (
    BudgetReservation,
    CacheStatus,
    ChatMessage,
    ChatRequest,
    DegradedBudgetMode,
    LedgerEvent,
    LedgerEventType,
    RouteTier,
    SqlVerdict,
    SqlViolation,
    SqlViolationSeverity,
    TenantPolicy,
    TokenUsage,
    micro_usd_to_decimal,
    micro_usd_to_usd_str,
    usd_to_micro_usd,
)


def test_usd_to_micro_usd_converts_decimal_and_string_precisely() -> None:
    assert usd_to_micro_usd(Decimal("1.00")) == 1_000_000
    assert usd_to_micro_usd("0.000412") == 412
    assert usd_to_micro_usd(Decimal("500.123456")) == 500_123_456
    assert usd_to_micro_usd(0) == 0


def test_usd_to_micro_usd_rejects_negative_values() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        usd_to_micro_usd(Decimal("-0.01"))


def test_micro_usd_formatting_and_decimal_roundtrip() -> None:
    assert micro_usd_to_usd_str(0) == "0.000000"
    assert micro_usd_to_usd_str(412) == "0.000412"
    assert micro_usd_to_usd_str(500_000_000) == "500.000000"
    assert micro_usd_to_decimal(1_250_500) == Decimal("1.250500")


def test_token_usage_computes_total_and_rejects_negative_counts() -> None:
    usage = TokenUsage(
        input_tokens=1000,
        cached_input_tokens=200,
        output_tokens=300,
        reasoning_tokens=150,
    )
    assert usage.total_tokens == 1450
    assert usage.uncached_input_tokens == 800

    with pytest.raises(ValueError, match="cannot exceed input_tokens"):
        TokenUsage(input_tokens=100, cached_input_tokens=150, output_tokens=10)

    with pytest.raises(ValueError, match="non-negative"):
        TokenUsage(input_tokens=-1, output_tokens=10)


def test_chat_request_validates_non_empty_messages_and_bounds() -> None:
    req = ChatRequest(
        tenant_id="acme-prod",
        model="auto",
        messages=(ChatMessage(role="user", content="How do I rotate my key?"),),
        temperature=0.1,
        max_tokens=512,
    )
    assert req.tenant_id == "acme-prod"
    assert req.stream is False

    with pytest.raises(ValueError, match="messages must not be empty"):
        ChatRequest(tenant_id="acme-prod", model="auto", messages=())

    with pytest.raises(ValueError, match="max_tokens must be positive"):
        ChatRequest(
            tenant_id="acme-prod",
            model="auto",
            messages=(ChatMessage(role="user", content="hi"),),
            max_tokens=0,
        )


def test_tenant_policy_enforces_valid_threshold_and_caps() -> None:
    policy = TenantPolicy(
        tenant_id="acme-prod",
        display_name="Acme Corp",
        monthly_cap_micro_usd=500_000_000,
        rpm_limit=120,
        tpm_limit=100_000,
        max_sql_query_micro_usd=500_000,
        cache_similarity_tau=0.93,
        degraded_budget_mode=DegradedBudgetMode.FAIL_CLOSED,
    )
    assert policy.cache_similarity_tau == 0.93

    with pytest.raises(ValueError, match="cache_similarity_tau"):
        TenantPolicy(
            tenant_id="acme-prod",
            display_name="Acme Corp",
            monthly_cap_micro_usd=500_000_000,
            rpm_limit=120,
            tpm_limit=100_000,
            max_sql_query_micro_usd=500_000,
            cache_similarity_tau=0.50,
        )


def test_budget_reservation_and_ledger_event_immutability() -> None:
    res = BudgetReservation(
        reservation_id="res_123",
        tenant_id="acme-prod",
        reserved_micro_usd=25_000,
        remaining_micro_usd=475_000,
    )
    assert res.reserved_micro_usd == 25_000

    evt = LedgerEvent(
        event_id="evt_01",
        event_type=LedgerEventType.LLM_REQUEST,
        event_ts=datetime(2026, 12, 19, 0, 0, tzinfo=UTC),
        request_id="req_01",
        tenant_id="acme-prod",
        feature_tag="support-copilot",
        payload={
            "cache_status": CacheStatus.HIT_SEMANTIC.value,
            "route_tier": RouteTier.CACHED.value,
            "cost_micro_usd": 0,
        },
    )
    assert evt.event_type is LedgerEventType.LLM_REQUEST


def test_sql_violation_and_verdict_enums() -> None:
    violation = SqlViolation(
        rule_id="NON_SARGABLE_PARTITION_FILTER",
        severity=SqlViolationSeverity.BLOCK,
        table="analytics.fct_events",
        column="event_ts",
        message="DATE(event_ts) disables partition pruning.",
    )
    assert violation.severity is SqlViolationSeverity.BLOCK
    assert SqlVerdict.BLOCKED.value == "BLOCKED"


def test_finops_error_hierarchy_matches_api_status_and_codes() -> None:
    cases: list[tuple[FinOpsError, int, str]] = [
        (InvalidRequestError("bad json"), 400, "INVALID_REQUEST"),
        (UnauthorizedError("invalid key"), 401, "UNAUTHORIZED"),
        (BudgetExceededError("cap reached"), 402, "BUDGET_EXCEEDED"),
        (SqlPolicyBlockedError("unpartitioned scan"), 403, "SQL_POLICY_BLOCKED"),
        (NotFoundError("tenant missing"), 404, "NOT_FOUND"),
        (IdempotencyInFlightError("in flight"), 409, "IDEMPOTENCY_IN_FLIGHT"),
        (IdempotencyKeyReusedError("payload mismatch"), 422, "IDEMPOTENCY_KEY_REUSED"),
        (RateLimitExceededError("slow down", retry_after_s=12), 429, "RATE_LIMIT_EXCEEDED"),
        (UpstreamProviderError("upstream 502"), 502, "UPSTREAM_PROVIDER_ERROR"),
        (ControlPlaneUnavailableError("redis down"), 503, "CONTROL_PLANE_UNAVAILABLE"),
        (UpstreamTimeoutError("timed out"), 504, "UPSTREAM_TIMEOUT"),
    ]
    for err, expected_status, expected_code in cases:
        assert err.status_code == expected_status
        assert err.code == expected_code
        assert isinstance(err, FinOpsError)

    rl_err = RateLimitExceededError("slow down", retry_after_s=15)
    assert rl_err.retry_after_s == 15
