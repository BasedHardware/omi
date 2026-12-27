-- Quiet Home row for one namespace/build, split by audience.
-- owner_audience is 1 for an owner in the mobile-home-quiet-owner-row-v2 test arm and NULL for a paying monthly reader.
-- Builds released before it send no property and show the row only to paying monthly readers.
SELECT event, owner_audience, count(*) AS emitted, count(DISTINCT distinct_id) AS people
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Subscription Quiet Row Shown',
    'Subscription Quiet Row Tapped'
  )
GROUP BY event, owner_audience
ORDER BY event, owner_audience;
