from __future__ import annotations

import io
import json

from prometheus_client import CollectorRegistry

from finops.domain.models import CacheStatus, RouteTier, TokenUsage
from finops.telemetry.logging import EntryPoint, bind_run_logger, configure_logging
from finops.telemetry.metrics import (
    FORBIDDEN_METRIC_LABELS,
    FinOpsMetrics,
    build_genai_span_attributes,
)


def test_structured_logger_emits_json_with_correlation_and_redacts_secrets_and_prompts() -> None:
    stream = io.StringIO()
    configure_logging(stream=stream, level="INFO")
    log = bind_run_logger(
        entry_point=EntryPoint.HTTP_GATEWAY,
        request_id="req_test_001",
        tenant_id="acme-prod",
    )
    log.info(
        "llm_request_completed",
        authorization="Bearer fcp_live_12345678_supersecretvalue",
        api_key="fcp_live_12345678_supersecretvalue",
        messages=[{"role": "user", "content": "My SSN is 123-45-6789"}],
        prompt="Secret customer prompt text",
        note="leaked Bearer fcp_live_12345678_supersecretvalue inside string",
        cost_micro_usd=412,
    )

    raw_line = stream.getvalue().strip()
    record = json.loads(raw_line)
    assert record["event"] == "llm_request_completed"
    assert record["request_id"] == "req_test_001"
    assert record["entry_point"] == "http_gateway"
    assert record["tenant_id"] == "acme-prod"
    assert record["cost_micro_usd"] == 412
    assert record["authorization"] == "[REDACTED]"
    assert record["api_key"] == "[REDACTED]"
    assert record["messages"] == "[REDACTED]"
    assert record["prompt"] == "[REDACTED]"
    assert "supersecretvalue" not in raw_line
    assert "123-45-6789" not in raw_line
    assert "Secret customer prompt text" not in raw_line


def test_prometheus_metrics_enforce_bounded_cardinality_and_record_observations() -> None:
    registry = CollectorRegistry()
    metrics = FinOpsMetrics(registry=registry)

    metrics.record_http_request(
        method="POST",
        route="/v1/chat/completions",
        status_code=200,
        duration_s=0.02,
    )
    metrics.record_gateway_overhead(
        cache_status=CacheStatus.HIT_SEMANTIC,
        route_tier=RouteTier.CACHED,
        overhead_s=0.018,
    )
    metrics.record_llm_usage(
        provider="mock",
        routed_model="mock-fast-v1",
        route_tier=RouteTier.FAST,
        usage=TokenUsage(input_tokens=120, output_tokens=45),
        cost_micro_usd=30,
        saved_micro_usd=500,
        savings_source="router",
    )
    metrics.record_cache_outcome("hit_semantic")
    metrics.set_circuit_breaker_state("cache_l2", 0)
    metrics.record_sql_decision(
        dialect="bigquery",
        verdict="BLOCKED",
        primary_rule="NON_SARGABLE_PARTITION_FILTER",
        saved_micro_usd=2_441_406,
    )
    metrics.set_ledger_outbox_lag("redis_stream", 12)
    metrics.record_ledger_spillover("stream_timeout")

    # Verify zero high-cardinality forbidden labels exist on any registered metric
    for metric_family in registry.collect():
        for sample in metric_family.samples:
            overlap = FORBIDDEN_METRIC_LABELS.intersection(sample.labels.keys())
            assert not overlap, f"Forbidden label(s) {overlap} on {metric_family.name}"

    cost_total = registry.get_sample_value(
        "finops_llm_cost_usd_total",
        {"provider": "mock", "routed_model": "mock-fast-v1", "route_tier": "fast"},
    )
    assert cost_total == 0.00003


def test_genai_span_attributes_follow_otel_semantic_conventions() -> None:
    attrs = build_genai_span_attributes(
        provider="gcp.vertex_ai",
        request_model="auto",
        response_model="gemini-2.0-flash",
        usage=TokenUsage(
            input_tokens=500,
            cached_input_tokens=100,
            output_tokens=120,
            reasoning_tokens=30,
        ),
        finish_reason="stop",
        cache_status=CacheStatus.MISS,
        cost_micro_usd=185,
        saved_micro_usd=900,
        fallback_used=False,
    )
    assert attrs["gen_ai.operation.name"] == "chat"
    assert attrs["gen_ai.provider.name"] == "gcp.vertex_ai"
    assert attrs["gen_ai.request.model"] == "auto"
    assert attrs["gen_ai.response.model"] == "gemini-2.0-flash"
    assert attrs["gen_ai.usage.input_tokens"] == 500
    assert attrs["gen_ai.usage.cache_read.input_tokens"] == 100
    assert attrs["gen_ai.usage.output_tokens"] == 120
    assert attrs["gen_ai.usage.reasoning.output_tokens"] == 30
    assert attrs["gen_ai.response.finish_reasons"] == ("stop",)
    assert attrs["finops.cache.status"] == "MISS"
    assert attrs["finops.cost.micro_usd"] == 185
