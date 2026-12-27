-- Presence by build. Each event is the sum of one phone since its previous event, not one recording.
SELECT event, COUNT(*) FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
AND event = 'WAL Refusal Recovery Daily'
GROUP BY event;
