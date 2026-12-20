"""Effective-dated LLM token pricing catalog and BigQuery scan cost math (micro-USD)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from finops.domain.errors import NotFoundError
from finops.domain.models import TokenUsage

TOKENS_PER_MILLION = 1_000_000
BYTES_PER_TIB = 1024**4
BIGQUERY_MIN_BILLABLE_BYTES = 10 * 1024 * 1024  # 10 MiB minimum per referenced table
BIGQUERY_ON_DEMAND_MICRO_USD_PER_TIB = 6_250_000  # $6.25 / TiB


def _ceil_div(numerator: int, denominator: int) -> int:
    if numerator <= 0:
        return 0
    return (numerator + denominator - 1) // denominator


@dataclass(frozen=True, slots=True)
class ModelPrice:
    model_id: str
    provider: str
    pricing_version: str
    effective_from: date
    input_micro_usd_per_1m: int
    cached_input_micro_usd_per_1m: int
    output_micro_usd_per_1m: int
    reasoning_micro_usd_per_1m: int

    def __post_init__(self) -> None:
        if (
            self.input_micro_usd_per_1m < 0
            or self.cached_input_micro_usd_per_1m < 0
            or self.output_micro_usd_per_1m < 0
            or self.reasoning_micro_usd_per_1m < 0
        ):
            raise ValueError("pricing rates must be non-negative")


class ModelPricingCatalog:
    """Versioned, effective-dated model pricing registry using exact integer micro-USD."""

    def __init__(self, prices: tuple[ModelPrice, ...]) -> None:
        self._by_model: dict[str, list[ModelPrice]] = {}
        for price in prices:
            self._by_model.setdefault(price.model_id, []).append(price)
        for entries in self._by_model.values():
            entries.sort(key=lambda item: item.effective_from)

    def get_price(self, model_id: str, *, as_of: date | None = None) -> ModelPrice:
        entries = self._by_model.get(model_id)
        if not entries:
            raise NotFoundError(f"Unknown model_id '{model_id}' in pricing catalog")
        target_date = as_of if as_of is not None else date.today()
        effective = [entry for entry in entries if entry.effective_from <= target_date]
        if not effective:
            raise NotFoundError(
                f"No effective pricing for model_id '{model_id}' on {target_date.isoformat()}"
            )
        return effective[-1]

    def calculate_cost_micro_usd(
        self,
        *,
        model_id: str,
        usage: TokenUsage,
        as_of: date | None = None,
    ) -> int:
        if usage.total_tokens == 0:
            return 0
        price = self.get_price(model_id, as_of=as_of)
        weighted_tokens = (
            usage.uncached_input_tokens * price.input_micro_usd_per_1m
            + usage.cached_input_tokens * price.cached_input_micro_usd_per_1m
            + usage.output_tokens * price.output_micro_usd_per_1m
            + usage.reasoning_tokens * price.reasoning_micro_usd_per_1m
        )
        return _ceil_div(weighted_tokens, TOKENS_PER_MILLION)

    def estimate_max_cost_micro_usd(
        self,
        *,
        model_id: str,
        estimated_input_tokens: int,
        max_output_tokens: int,
        as_of: date | None = None,
    ) -> int:
        usage = TokenUsage(
            input_tokens=max(0, estimated_input_tokens),
            output_tokens=max(0, max_output_tokens),
        )
        return self.calculate_cost_micro_usd(model_id=model_id, usage=usage, as_of=as_of)


def calculate_bigquery_scan_micro_usd(
    estimated_bytes: int,
    *,
    table_count: int = 1,
    rate_micro_usd_per_tib: int = BIGQUERY_ON_DEMAND_MICRO_USD_PER_TIB,
) -> tuple[int, int]:
    """Return (billable_bytes, cost_micro_usd) honoring BigQuery's 10 MiB per-table minimum."""
    if estimated_bytes <= 0:
        return 0, 0
    min_billable = max(1, table_count) * BIGQUERY_MIN_BILLABLE_BYTES
    billable_bytes = max(estimated_bytes, min_billable)
    cost_micro_usd = _ceil_div(billable_bytes * rate_micro_usd_per_tib, BYTES_PER_TIB)
    return billable_bytes, cost_micro_usd


def default_pricing_catalog() -> ModelPricingCatalog:
    """Default 2026 pricing catalog covering local mock tiers, Gemini, and OpenAI baselines."""
    eff = date(2026, 1, 1)
    return ModelPricingCatalog(
        prices=(
            ModelPrice(
                model_id="mock-fast-v1",
                provider="mock",
                pricing_version="2026-01",
                effective_from=eff,
                input_micro_usd_per_1m=100_000,  # $0.10 / 1M
                cached_input_micro_usd_per_1m=25_000,
                output_micro_usd_per_1m=400_000,  # $0.40 / 1M
                reasoning_micro_usd_per_1m=400_000,
            ),
            ModelPrice(
                model_id="mock-frontier-v1",
                provider="mock",
                pricing_version="2026-01",
                effective_from=eff,
                input_micro_usd_per_1m=2_500_000,  # $2.50 / 1M
                cached_input_micro_usd_per_1m=625_000,
                output_micro_usd_per_1m=10_000_000,  # $10.00 / 1M
                reasoning_micro_usd_per_1m=10_000_000,
            ),
            ModelPrice(
                model_id="gemini-2.0-flash",
                provider="gcp.vertex_ai",
                pricing_version="2026-01",
                effective_from=eff,
                input_micro_usd_per_1m=100_000,
                cached_input_micro_usd_per_1m=25_000,
                output_micro_usd_per_1m=400_000,
                reasoning_micro_usd_per_1m=400_000,
            ),
            ModelPrice(
                model_id="gemini-2.5-flash",
                provider="gcp.vertex_ai",
                pricing_version="2026-01",
                effective_from=eff,
                input_micro_usd_per_1m=150_000,
                cached_input_micro_usd_per_1m=37_500,
                output_micro_usd_per_1m=600_000,
                reasoning_micro_usd_per_1m=600_000,
            ),
            ModelPrice(
                model_id="gemini-2.5-pro",
                provider="gcp.vertex_ai",
                pricing_version="2026-01",
                effective_from=eff,
                input_micro_usd_per_1m=1_250_000,
                cached_input_micro_usd_per_1m=312_500,
                output_micro_usd_per_1m=10_000_000,
                reasoning_micro_usd_per_1m=10_000_000,
            ),
            ModelPrice(
                model_id="gpt-4o-mini",
                provider="openai",
                pricing_version="2026-01",
                effective_from=eff,
                input_micro_usd_per_1m=150_000,
                cached_input_micro_usd_per_1m=75_000,
                output_micro_usd_per_1m=600_000,
                reasoning_micro_usd_per_1m=600_000,
            ),
            ModelPrice(
                model_id="gpt-4o",
                provider="openai",
                pricing_version="2026-01",
                effective_from=eff,
                input_micro_usd_per_1m=2_500_000,
                cached_input_micro_usd_per_1m=1_250_000,
                output_micro_usd_per_1m=10_000_000,
                reasoning_micro_usd_per_1m=10_000_000,
            ),
        )
    )
