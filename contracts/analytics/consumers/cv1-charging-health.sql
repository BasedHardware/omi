SELECT event, count(*) FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event = 'Mobile CV1 Charging Health Daily'
GROUP BY event;
