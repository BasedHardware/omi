-- Registry presence fixture. For cohort analysis use mobile-home-row-latency.hogql.
SELECT event, count(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN ('home_row_clock_started', 'home_row_first_visible', 'home_row_completed_visible')
GROUP BY event
ORDER BY event;
