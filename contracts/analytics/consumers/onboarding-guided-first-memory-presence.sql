-- Guided first memory events for one namespace/build: presence only, not completion.
SELECT event, count(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Onboarding Guided First Memory Questions Finished',
    'Onboarding Guided First Memory Save Shown',
    'Onboarding Guided First Memory Left'
  )
GROUP BY event ORDER BY event;
