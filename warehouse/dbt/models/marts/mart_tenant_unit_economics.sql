WITH llm_agg AS (
    SELECT
        event_date,
        tenant_id,
        feature_tag,
        SUM(request_count) AS llm_requests,
        SUM(cache_hit_count) AS llm_cache_hits,
        SUM(total_cost_micro_usd) AS llm_cost_micro_usd,
        SUM(total_baseline_micro_usd) AS llm_baseline_micro_usd,
        SUM(total_saved_micro_usd) AS llm_saved_micro_usd
    FROM {{ ref('fct_llm_spend') }}
    GROUP BY 1, 2, 3
),
sql_agg AS (
    SELECT
        event_date,
        tenant_id,
        feature_tag,
        SUM(query_count) AS sql_queries,
        SUM(blocked_count) AS sql_blocked_queries,
        SUM(total_actual_micro_usd) AS sql_cost_micro_usd,
        SUM(total_saved_micro_usd) AS sql_saved_micro_usd
    FROM {{ ref('fct_warehouse_scans') }}
    GROUP BY 1, 2, 3
),
keys AS (
    SELECT event_date, tenant_id, feature_tag FROM llm_agg
    UNION
    SELECT event_date, tenant_id, feature_tag FROM sql_agg
)
SELECT
    k.event_date,
    k.tenant_id,
    k.feature_tag,
    COALESCE(l.llm_requests, 0) AS llm_requests,
    COALESCE(l.llm_cache_hits, 0) AS llm_cache_hits,
    CASE
        WHEN COALESCE(l.llm_requests, 0) = 0 THEN 0.0
        ELSE CAST(COALESCE(l.llm_cache_hits, 0) AS DOUBLE) / CAST(l.llm_requests AS DOUBLE)
    END AS llm_cache_hit_rate,
    COALESCE(l.llm_cost_micro_usd, 0) AS llm_cost_micro_usd,
    COALESCE(l.llm_saved_micro_usd, 0) AS llm_saved_micro_usd,
    COALESCE(s.sql_queries, 0) AS sql_queries,
    COALESCE(s.sql_blocked_queries, 0) AS sql_blocked_queries,
    COALESCE(s.sql_cost_micro_usd, 0) AS sql_cost_micro_usd,
    COALESCE(s.sql_saved_micro_usd, 0) AS sql_saved_micro_usd,
    COALESCE(l.llm_cost_micro_usd, 0) + COALESCE(s.sql_cost_micro_usd, 0) AS total_cost_micro_usd,
    COALESCE(l.llm_saved_micro_usd, 0) + COALESCE(s.sql_saved_micro_usd, 0) AS total_saved_micro_usd,
    CAST(COALESCE(l.llm_cost_micro_usd, 0) + COALESCE(s.sql_cost_micro_usd, 0) AS DECIMAL(18, 6))
        / 1000000.0 AS total_cost_usd,
    CAST(COALESCE(l.llm_saved_micro_usd, 0) + COALESCE(s.sql_saved_micro_usd, 0) AS DECIMAL(18, 6))
        / 1000000.0 AS total_saved_usd
FROM keys k
LEFT JOIN llm_agg l
    ON k.event_date = l.event_date
   AND k.tenant_id = l.tenant_id
   AND k.feature_tag = l.feature_tag
LEFT JOIN sql_agg s
    ON k.event_date = s.event_date
   AND k.tenant_id = s.tenant_id
   AND k.feature_tag = s.feature_tag
