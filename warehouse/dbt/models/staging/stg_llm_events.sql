SELECT
    event_id,
    request_id,
    tenant_id,
    feature_tag,
    CAST(event_ts AS TIMESTAMP) AS event_ts,
    CAST(event_ts AS DATE) AS event_date,
    provider,
    requested_model,
    routed_model,
    route_tier,
    cache_status,
    CAST(input_tokens AS BIGINT) AS input_tokens,
    CAST(output_tokens AS BIGINT) AS output_tokens,
    CAST(cached_input_tokens AS BIGINT) AS cached_input_tokens,
    CAST(reasoning_tokens AS BIGINT) AS reasoning_tokens,
    CAST(cost_micro_usd AS BIGINT) AS cost_micro_usd,
    CAST(baseline_micro_usd AS BIGINT) AS baseline_micro_usd,
    GREATEST(CAST(baseline_micro_usd AS BIGINT) - CAST(cost_micro_usd AS BIGINT), 0) AS saved_micro_usd,
    CAST(gateway_overhead_ms AS DOUBLE) AS gateway_overhead_ms,
    CAST(upstream_latency_ms AS DOUBLE) AS upstream_latency_ms
FROM {{ source('finops_raw', 'raw_llm_events') }}
WHERE event_id IS NOT NULL
  AND tenant_id IS NOT NULL
