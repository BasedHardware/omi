-- Offline/PostHog SQL projection: bind one namespace and build.
-- Closed properties only: trigger, result. Group by them for the quality KPI.
SELECT event, COUNT(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Conversation Reprocess Requested'
  )
GROUP BY event;
