-- Production PostHog ingestion samples WAL Custody Audit at 0.1% (contracts/analytics/posthog.json);
-- posthog_query in wal-custody-audit.json reweights rows by 100 / omi_sample_pct.
-- The offline SQLite projection here only proves the event is emitted.
SELECT event, COUNT(*) FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
AND event = 'WAL Custody Audit' GROUP BY event;
