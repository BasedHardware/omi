-- Presence by build. Each event is one nonempty snapshot, not one recording.
SELECT event, COUNT(*) FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
AND event = 'WAL Local Failures Daily'
GROUP BY event;
