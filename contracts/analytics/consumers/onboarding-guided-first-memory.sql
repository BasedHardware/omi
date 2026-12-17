-- Guided first memory early signs for one namespace/build: save results and exits by screen.
SELECT event, result, exit, screen, count(*) AS emitted, count(DISTINCT distinct_id) AS people
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Onboarding Guided First Memory Questions Finished',
    'Onboarding Guided First Memory Save Shown',
    'Onboarding Guided First Memory Left'
  )
GROUP BY event, result, exit, screen
ORDER BY event, emitted DESC;
