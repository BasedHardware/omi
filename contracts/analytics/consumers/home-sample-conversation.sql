-- Home sample conversation per event for one namespace/build: shown, opened and dismissed.
SELECT event, COUNT(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Home Sample Conversation Shown',
    'Home Sample Conversation Opened',
    'Home Sample Conversation Dismissed'
  )
GROUP BY event;
