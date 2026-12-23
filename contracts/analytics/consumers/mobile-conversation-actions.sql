-- Count action taps separately from delete confirmations. Break confirmations
-- down by surface and count in PostHog. An Undo does not retract a confirmation.
SELECT event, count(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN ('Conversation Action', 'Conversation Delete Confirmed')
GROUP BY event
ORDER BY event;
