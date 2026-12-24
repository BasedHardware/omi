-- Surface an unacknowledged revision as a retryable wait on every replica.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS capture_wait_revision bigint;
