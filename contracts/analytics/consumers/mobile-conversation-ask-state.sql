-- Presence of the Ask-opened signal in one mobile namespace and build. The question (was the
-- conversation live, finishing or finished when Ask was opened) is answered by breaking this event
-- down by its `conversation_state` property in PostHog; the checked projection here only proves the
-- event is emitted.
SELECT event, count(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN ('Conversation Ask Opened')
GROUP BY event
ORDER BY event;
