-- Singular dbt reconciliation test: fails if aggregated mart spend diverges from raw LLM ledger.
WITH raw_totals AS (
    SELECT COALESCE(SUM(cost_micro_usd), 0) AS raw_micro_usd
    FROM {{ ref('stg_llm_events') }}
),
mart_totals AS (
    SELECT COALESCE(SUM(llm_cost_micro_usd), 0) AS mart_micro_usd
    FROM {{ ref('mart_tenant_unit_economics') }}
)
SELECT
    r.raw_micro_usd,
    m.mart_micro_usd,
    ABS(r.raw_micro_usd - m.mart_micro_usd) AS delta_micro_usd
FROM raw_totals r
CROSS JOIN mart_totals m
WHERE ABS(r.raw_micro_usd - m.mart_micro_usd) > 0
