-- Anonymous debits outlive account deletion. Install manually before enabling retry.
CREATE TABLE recording_retry_budget (
    opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    seconds double precision NOT NULL CHECK (seconds > 0 AND seconds < 'Infinity')
);
CREATE INDEX recording_retry_due ON recording_retry_budget(opened_at);
