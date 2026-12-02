-- Shown, Tapped and Dismissed per threshold (50 or 70) for one namespace/build: the 50% versus 70% question.
SELECT threshold, event, count(*) AS emitted, count(DISTINCT distinct_id) AS people
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Plan Minutes Warning Shown',
    'Plan Minutes Warning Tapped',
    'Plan Minutes Warning Dismissed'
  )
GROUP BY threshold, event
ORDER BY threshold, event;
