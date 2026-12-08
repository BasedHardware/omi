CREATE SEQUENCE session_claim_token;
ALTER TABLE session_chunks
    ADD COLUMN ready_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    ADD COLUMN authorized_at timestamptz,
    ADD CHECK (authorized_at IS NULL OR reserved_at IS NOT NULL);
CREATE INDEX session_compute_reclaim ON session_chunks (route,lease_until)
    WHERE state = 'reserved' AND authorized_at IS NULL;
