SELECT
    event_date,
    tenant_id,
    feature_tag,
    provider,
    routed_model,
    route_tier,
    COUNT(*) AS request_count,
    SUM(CASE WHEN cache_status IN ('HIT_L1', 'HIT_SEMANTIC') THEN 1 ELSE 0 END) AS cache_hit_count,
    SUM(input_tokens) AS total_input_tokens,
    SUM(output_tokens) AS total_output_tokens,
    SUM(cached_input_tokens) AS total_cached_input_tokens,
    SUM(reasoning_tokens) AS total_reasoning_tokens,
    SUM(cost_micro_usd) AS total_cost_micro_usd,
    SUM(baseline_micro_usd) AS total_baseline_micro_usd,
    SUM(saved_micro_usd) AS total_saved_micro_usd,
    CAST(SUM(cost_micro_usd) AS DECIMAL(18, 6)) / 1000000.0 AS total_cost_usd,
    CAST(SUM(saved_micro_usd) AS DECIMAL(18, 6)) / 1000000.0 AS total_saved_usd,
    AVG(gateway_overhead_ms) AS avg_gateway_overhead_ms
FROM {{ ref('stg_llm_events') }}
GROUP BY 1, 2, 3, 4, 5, 6
