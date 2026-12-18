from __future__ import annotations

from datetime import date

import pytest

from finops.domain.errors import NotFoundError
from finops.domain.models import TokenUsage
from finops.domain.pricing import (
    BIGQUERY_MIN_BILLABLE_BYTES,
    BIGQUERY_ON_DEMAND_MICRO_USD_PER_TIB,
    ModelPrice,
    ModelPricingCatalog,
    calculate_bigquery_scan_micro_usd,
    default_pricing_catalog,
)


def test_catalog_calculates_exact_micro_usd_with_cached_and_reasoning_tokens() -> None:
    catalog = ModelPricingCatalog(
        prices=(
            ModelPrice(
                model_id="gemini-2.5-pro",
                provider="gcp.vertex_ai",
                pricing_version="2026-01",
                effective_from=date(2026, 1, 1),
                input_micro_usd_per_1m=1_250_000,  # $1.25 / 1M
                cached_input_micro_usd_per_1m=312_500,  # $0.3125 / 1M (75% off)
                output_micro_usd_per_1m=10_000_000,  # $10.00 / 1M
                reasoning_micro_usd_per_1m=10_000_000,  # $10.00 / 1M
            ),
        )
    )
    usage = TokenUsage(
        input_tokens=1_000_000,
        cached_input_tokens=400_000,  # 600k uncached + 400k cached
        output_tokens=200_000,
        reasoning_tokens=100_000,
    )
    cost = catalog.calculate_cost_micro_usd(
        model_id="gemini-2.5-pro",
        usage=usage,
        as_of=date(2026, 12, 19),
    )
    # 600k * 1.25 = $0.75 (750,000)
    # 400k * 0.3125 = $0.125 (125,000)
    # 200k * 10.00 = $2.00 (2,000,000)
    # 100k * 10.00 = $1.00 (1,000,000)
    # Total = 3,875,000 micro-USD ($3.875000)
    assert cost == 3_875_000


def test_catalog_uses_ceiling_rounding_for_fractional_micro_usd() -> None:
    catalog = default_pricing_catalog()
    usage = TokenUsage(input_tokens=1, output_tokens=1)
    cost = catalog.calculate_cost_micro_usd(
        model_id="gemini-2.0-flash",
        usage=usage,
        as_of=date(2026, 12, 19),
    )
    # Non-zero usage always bills at least 1 micro-USD (never rounds down to 0)
    assert cost >= 1
    assert isinstance(cost, int)


def test_catalog_returns_zero_for_zero_token_usage() -> None:
    catalog = default_pricing_catalog()
    cost = catalog.calculate_cost_micro_usd(
        model_id="gemini-2.0-flash",
        usage=TokenUsage(input_tokens=0, output_tokens=0),
    )
    assert cost == 0


def test_catalog_selects_latest_effective_dated_price_version() -> None:
    catalog = ModelPricingCatalog(
        prices=(
            ModelPrice(
                model_id="gpt-4o",
                provider="openai",
                pricing_version="2025-01",
                effective_from=date(2025, 1, 1),
                input_micro_usd_per_1m=5_000_000,
                cached_input_micro_usd_per_1m=2_500_000,
                output_micro_usd_per_1m=15_000_000,
                reasoning_micro_usd_per_1m=15_000_000,
            ),
            ModelPrice(
                model_id="gpt-4o",
                provider="openai",
                pricing_version="2026-06",
                effective_from=date(2026, 6, 1),
                input_micro_usd_per_1m=2_500_000,
                cached_input_micro_usd_per_1m=1_250_000,
                output_micro_usd_per_1m=10_000_000,
                reasoning_micro_usd_per_1m=10_000_000,
            ),
        )
    )
    old_price = catalog.get_price("gpt-4o", as_of=date(2026, 1, 15))
    new_price = catalog.get_price("gpt-4o", as_of=date(2026, 12, 19))
    assert old_price.pricing_version == "2025-01"
    assert new_price.pricing_version == "2026-06"


def test_catalog_raises_not_found_for_unknown_model_or_before_effective_date() -> None:
    catalog = default_pricing_catalog()
    with pytest.raises(NotFoundError, match="unknown-model"):
        catalog.get_price("unknown-model")

    with pytest.raises(NotFoundError, match="No effective pricing"):
        catalog.get_price("gemini-2.0-flash", as_of=date(2020, 1, 1))


def test_estimate_max_reservation_micro_usd_uses_worst_case_output_tokens() -> None:
    catalog = default_pricing_catalog()
    est = catalog.estimate_max_cost_micro_usd(
        model_id="mock-frontier-v1",
        estimated_input_tokens=1000,
        max_output_tokens=1000,
    )
    price = catalog.get_price("mock-frontier-v1")
    expected_min = (
        1000 * price.input_micro_usd_per_1m + 1000 * price.output_micro_usd_per_1m
    ) // 1_000_000
    assert est >= expected_min
    assert est > 0


def test_bigquery_scan_cost_enforces_10mib_minimum_per_table_and_tib_rate() -> None:
    # 0 bytes scanned = $0 (e.g. metadata / cached)
    billable_zero, cost_zero = calculate_bigquery_scan_micro_usd(0, table_count=1)
    assert billable_zero == 0
    assert cost_zero == 0

    # Tiny 200 KB query across 2 tables bills 20 MiB minimum
    billable_tiny, cost_tiny = calculate_bigquery_scan_micro_usd(200_000, table_count=2)
    assert billable_tiny == 2 * BIGQUERY_MIN_BILLABLE_BYTES
    assert cost_tiny > 0

    # Exact 1 TiB scan bills $6.25 (6,250,000 micro-USD)
    one_tib = 1024**4
    billable_tib, cost_tib = calculate_bigquery_scan_micro_usd(one_tib, table_count=1)
    assert billable_tib == one_tib
    assert cost_tib == BIGQUERY_ON_DEMAND_MICRO_USD_PER_TIB
