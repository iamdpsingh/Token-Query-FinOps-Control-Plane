SELECT
    event_date,
    tenant_id,
    feature_tag,
    dialect,
    verdict,
    COUNT(*) AS query_count,
    SUM(CASE WHEN verdict = 'BLOCKED' THEN 1 ELSE 0 END) AS blocked_count,
    SUM(estimated_bytes) AS total_estimated_bytes,
    SUM(billable_bytes) AS total_billable_bytes,
    SUM(actual_micro_usd) AS total_actual_micro_usd,
    SUM(saved_micro_usd) AS total_saved_micro_usd,
    CAST(SUM(actual_micro_usd) AS DECIMAL(18, 6)) / 1000000.0 AS total_actual_usd,
    CAST(SUM(saved_micro_usd) AS DECIMAL(18, 6)) / 1000000.0 AS total_saved_usd
FROM {{ ref('stg_sql_events') }}
GROUP BY 1, 2, 3, 4, 5
