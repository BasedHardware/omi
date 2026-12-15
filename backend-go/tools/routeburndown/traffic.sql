-- One aggregate (run at ro-prod): requests and request-seconds per service, method and collapsed path template,
-- last 24 h. Segments collapse to {id} as KB apid-first-write-wave-2026-12-15.md section 1 does. Route templates and
-- counts only. bq treats a leading "--" line as a flag: strip comments before passing the query, e.g.
--   bq query --use_legacy_sql=false --format=csv --max_rows=100000 -- "$(grep -v "^--" traffic.sql)" > traffic.csv
WITH r AS (
  SELECT resource.labels.service_name AS service,
         httpRequest.requestMethod AS method,
         REGEXP_EXTRACT(httpRequest.requestUrl, r'^[a-z]+://[^/]+(/[^?#]*)') AS path,
         httpRequest.latency AS latency,
         httpRequest.status AS status
  FROM `based-hardware.cloud_run_logs.run_googleapis_com_requests_*`
  WHERE _TABLE_SUFFIX >= FORMAT_DATE('%Y%m%d', DATE_SUB(CURRENT_DATE(), INTERVAL 1 DAY))
    AND timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR)
    AND resource.labels.service_name IN ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration', 'backend-listen')
), t AS (
  SELECT service, method, latency, status,
    IFNULL(ARRAY_TO_STRING(ARRAY(
      SELECT CASE
        WHEN REGEXP_CONTAINS(s, r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$') THEN '{id}'
        WHEN REGEXP_CONTAINS(s, r'^[0-9]+$') THEN '{id}'
        WHEN STARTS_WITH(s, 'bp_') THEN '{bp}'
        WHEN REGEXP_CONTAINS(s, r'[@%:=+]') THEN '{id}'
        WHEN LENGTH(s) >= 12 AND REGEXP_CONTAINS(s, r'[0-9]') THEN '{id}'
        WHEN LENGTH(s) >= 16 AND REGEXP_CONTAINS(s, r'[a-z]') AND REGEXP_CONTAINS(s, r'[A-Z]') THEN '{id}'
        WHEN LENGTH(s) >= 28 THEN '{id}'
        ELSE s END
      FROM UNNEST(SPLIT(path, '/')) AS s WITH OFFSET o ORDER BY o), '/'), '(none)') AS template
  FROM r
)
SELECT service, method, template,
       COUNT(*) AS requests,
       ROUND(SUM(latency), 1) AS request_seconds,
       COUNTIF(status BETWEEN 200 AND 299) AS s2xx,
       COUNTIF(status = 404) AS s404,
       COUNTIF(status = 409) AS s409,
       COUNTIF(status = 429) AS s429,
       COUNTIF(status = 503) AS s503,
       COUNTIF(status >= 500) AS s5xx
FROM t
GROUP BY service, method, template
HAVING requests >= 50
ORDER BY requests DESC
