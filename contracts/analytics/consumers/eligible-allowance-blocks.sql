-- Registry presence fixture. For breakdowns use eligible-allowance-blocks.hogql.
SELECT event, COUNT(*) AS rendered
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event = 'Allowance Block Shown'
GROUP BY event;
