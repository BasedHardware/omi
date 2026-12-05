-- Presence per event for one namespace/build (what the registry check runs). The per-threshold read is plan-minutes-warning.sql.
SELECT event, COUNT(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Plan Minutes Warning Shown',
    'Plan Minutes Warning Tapped',
    'Plan Minutes Warning Dismissed'
  )
GROUP BY event;
