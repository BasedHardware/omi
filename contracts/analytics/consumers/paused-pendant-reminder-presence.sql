SELECT event, COUNT(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Paused Omi Reminder Enrolled',
    'Paused Omi Reminder Notified',
    'Paused Omi Reminder Tapped',
    'Paused Omi Reminder Resumed',
    'Paused Omi Reminder Recorded'
  )
GROUP BY event;
