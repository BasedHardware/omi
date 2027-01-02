-- Selection toolbar and episode deletes carry a count after confirmation.
-- Other surfaces count taps. Neither signal establishes a completed deletion.
SELECT event, count(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN ('Conversation Action')
GROUP BY event
ORDER BY event;
