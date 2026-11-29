-- Presence of the manual-End signal in one mobile namespace and build. The question (Ends per
-- person per day, accepted share, wait for the server's answer) is answered in PostHog by counting
-- this event per person, breaking it down by `result` and reading `response_ms` percentiles, with
-- rows weighted by 100 / omi_sample_pct; the checked projection here only proves the event is emitted.
SELECT event, count(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN ('Conversation Manual End')
GROUP BY event
ORDER BY event;
