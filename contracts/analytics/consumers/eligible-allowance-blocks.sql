-- Offline/PostHog presence check, scoped to one namespace and build.
SELECT event, COUNT(*) AS rendered
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event = 'Allowance Block Shown'
GROUP BY event;
