ALTER TABLE sessions
    ADD COLUMN summary_obligated_at timestamptz,
    ADD COLUMN summary_obligated_rev text,
    ADD COLUMN summary_delivered_at timestamptz,
    ADD COLUMN summary_disposition text,
    ADD COLUMN summary_attempts bigint,
    ADD COLUMN summary_committed_retries bigint;
