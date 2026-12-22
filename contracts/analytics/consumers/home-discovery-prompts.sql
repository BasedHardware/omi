SELECT event, COUNT(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Home Mac Card Shown',
    'Home Mac Card Tapped',
    'Home Mac Card Dismissed',
    'Home Tasks Card Shown',
    'Home Tasks Card Tapped',
    'Home Tasks Card Dismissed',
    'Home Remote Card Shown',
    'Home Remote Card Tapped',
    'Home Remote Card Dismissed',
    'Settings Get Mac Tapped'
  )
GROUP BY event;
