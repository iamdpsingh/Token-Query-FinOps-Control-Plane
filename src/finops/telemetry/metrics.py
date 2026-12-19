"""OpenTelemetry GenAI (gen_ai.*) span attributes and bounded-cardinality Prometheus metrics."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

from finops.domain.models import MICRO_USD_PER_USD, CacheStatus, RouteTier, TokenUsage

FORBIDDEN_METRIC_LABELS = frozenset(
    {
        "tenant_id",
        "request_id",
        "api_key",
        "api_key_id",
        "prompt_sha256",
        "raw_sql",
        "user_id",
        "email",
    }
)

_HTTP_LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.035, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
_OVERHEAD_BUCKETS = (0.001, 0.003, 0.005, 0.01, 0.015, 0.025, 0.035, 0.05, 0.1, 0.25)
_TOKEN_BUCKETS = (16, 64, 128, 256, 512, 1024, 2048, 4096, 8192, 16384, 32768)


def _status_class(status_code: int) -> str:
    return f"{status_code // 100}xx"


class FinOpsMetrics:
    """Bounded-cardinality RED/USE and GenAI Prometheus metrics container."""

    def __init__(self, *, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry if registry is not None else CollectorRegistry()

        self.http_request_duration = Histogram(
            "http_server_request_duration_seconds",
            "HTTP request latency histogram by method, route template, and status class.",
            labelnames=("method", "route", "status_class"),
            buckets=_HTTP_LATENCY_BUCKETS,
            registry=self.registry,
        )
        self.gateway_overhead = Histogram(
            "finops_gateway_overhead_seconds",
            "Control-plane overhead excluding upstream LLM inference time.",
            labelnames=("cache_status", "route_tier"),
            buckets=_OVERHEAD_BUCKETS,
            registry=self.registry,
        )
        self.genai_token_usage = Histogram(
            "gen_ai_client_token_usage",
            "OpenTelemetry GenAI token usage histogram per provider, model, and token type.",
            labelnames=("gen_ai_provider_name", "gen_ai_request_model", "gen_ai_token_type"),
            buckets=_TOKEN_BUCKETS,
            registry=self.registry,
        )
        self.llm_cost_usd = Counter(
            "finops_llm_cost_usd_total",
            "Cumulative settled LLM spend in USD.",
            labelnames=("provider", "routed_model", "route_tier"),
            registry=self.registry,
        )
        self.llm_saved_usd = Counter(
            "finops_llm_saved_usd_total",
            "Cumulative LLM spend saved in USD by savings source.",
            labelnames=("savings_source",),
            registry=self.registry,
        )
        self.cache_requests = Counter(
            "finops_cache_requests_total",
            "Semantic cache lookup outcomes.",
            labelnames=("outcome",),
            registry=self.registry,
        )
        self.circuit_breaker_state = Gauge(
            "finops_circuit_breaker_state",
            "Circuit breaker state (0=closed, 1=half_open, 2=open).",
            labelnames=("dependency",),
            registry=self.registry,
        )
        self.sql_queries = Counter(
            "finops_sql_queries_total",
            "Intercepted SQL queries by dialect, verdict, and primary rule.",
            labelnames=("dialect", "verdict", "primary_rule"),
            registry=self.registry,
        )
        self.sql_saved_usd = Counter(
            "finops_sql_saved_usd_total",
            "Projected warehouse spend prevented by SQL policy blocks in USD.",
            labelnames=("dialect",),
            registry=self.registry,
        )
        self.ledger_outbox_lag = Gauge(
            "finops_ledger_outbox_lag",
            "Pending events queued in async ledger outbox.",
            labelnames=("backend",),
            registry=self.registry,
        )
        self.ledger_spillover = Counter(
            "finops_ledger_spillover_total",
            "Ledger events spilled to structured fallback logs due to outbox outage.",
            labelnames=("reason",),
            registry=self.registry,
        )

    def record_http_request(
        self,
        *,
        method: str,
        route: str,
        status_code: int,
        duration_s: float,
    ) -> None:
        self.http_request_duration.labels(
            method=method.upper(),
            route=route,
            status_class=_status_class(status_code),
        ).observe(max(0.0, duration_s))

    def record_gateway_overhead(
        self,
        *,
        cache_status: CacheStatus,
        route_tier: RouteTier,
        overhead_s: float,
    ) -> None:
        self.gateway_overhead.labels(
            cache_status=cache_status.value,
            route_tier=route_tier.value,
        ).observe(max(0.0, overhead_s))

    def record_llm_usage(
        self,
        *,
        provider: str,
        routed_model: str,
        route_tier: RouteTier,
        usage: TokenUsage,
        cost_micro_usd: int,
        saved_micro_usd: int,
        savings_source: str | None = None,
    ) -> None:
        self.genai_token_usage.labels(provider, routed_model, "input").observe(usage.input_tokens)
        self.genai_token_usage.labels(provider, routed_model, "output").observe(usage.output_tokens)
        if cost_micro_usd > 0:
            self.llm_cost_usd.labels(
                provider=provider,
                routed_model=routed_model,
                route_tier=route_tier.value,
            ).inc(cost_micro_usd / MICRO_USD_PER_USD)
        if saved_micro_usd > 0 and savings_source is not None:
            self.llm_saved_usd.labels(savings_source=savings_source).inc(
                saved_micro_usd / MICRO_USD_PER_USD
            )

    def record_cache_outcome(self, outcome: str) -> None:
        self.cache_requests.labels(outcome=outcome).inc()

    def set_circuit_breaker_state(self, dependency: str, state_code: int) -> None:
        self.circuit_breaker_state.labels(dependency=dependency).set(state_code)

    def record_sql_decision(
        self,
        *,
        dialect: str,
        verdict: str,
        primary_rule: str,
        saved_micro_usd: int,
    ) -> None:
        self.sql_queries.labels(
            dialect=dialect,
            verdict=verdict,
            primary_rule=primary_rule,
        ).inc()
        if saved_micro_usd > 0:
            self.sql_saved_usd.labels(dialect=dialect).inc(saved_micro_usd / MICRO_USD_PER_USD)

    def set_ledger_outbox_lag(self, backend: str, lag: int) -> None:
        self.ledger_outbox_lag.labels(backend=backend).set(max(0, lag))

    def record_ledger_spillover(self, reason: str) -> None:
        self.ledger_spillover.labels(reason=reason).inc()


def build_genai_span_attributes(
    *,
    provider: str,
    request_model: str,
    response_model: str,
    usage: TokenUsage,
    finish_reason: str,
    cache_status: CacheStatus,
    cost_micro_usd: int,
    saved_micro_usd: int,
    fallback_used: bool,
) -> dict[str, str | int | bool | tuple[str, ...]]:
    """Build standard OpenTelemetry GenAI (gen_ai.*) + FinOps span attributes."""
    return {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": provider,
        "gen_ai.request.model": request_model,
        "gen_ai.response.model": response_model,
        "gen_ai.usage.input_tokens": usage.input_tokens,
        "gen_ai.usage.cache_read.input_tokens": usage.cached_input_tokens,
        "gen_ai.usage.output_tokens": usage.output_tokens,
        "gen_ai.usage.reasoning.output_tokens": usage.reasoning_tokens,
        "gen_ai.response.finish_reasons": (finish_reason,),
        "finops.cache.status": cache_status.value,
        "finops.cost.micro_usd": cost_micro_usd,
        "finops.saved.micro_usd": saved_micro_usd,
        "finops.fallback.used": fallback_used,
    }
