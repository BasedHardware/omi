SELECT result, COUNT(*) AS outcomes
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event = 'On Device Queue Outcome'
GROUP BY result;
