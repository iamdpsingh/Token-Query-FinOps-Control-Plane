SELECT
    event_id,
    request_id,
    tenant_id,
    feature_tag,
    CAST(event_ts AS TIMESTAMP) AS event_ts,
    CAST(event_ts AS DATE) AS event_date,
    dialect,
    verdict,
    primary_rule,
    CAST(estimated_bytes AS BIGINT) AS estimated_bytes,
    CAST(billable_bytes AS BIGINT) AS billable_bytes,
    CAST(estimated_micro_usd AS BIGINT) AS estimated_micro_usd,
    CAST(actual_micro_usd AS BIGINT) AS actual_micro_usd,
    CASE
        WHEN verdict = 'BLOCKED' THEN CAST(estimated_micro_usd AS BIGINT)
        ELSE 0
    END AS saved_micro_usd
FROM {{ source('finops_raw', 'raw_sql_events') }}
WHERE event_id IS NOT NULL
  AND tenant_id IS NOT NULL
