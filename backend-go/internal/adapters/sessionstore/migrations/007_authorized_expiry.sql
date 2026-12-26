CREATE INDEX session_compute_authorized_expiry ON session_chunks(lease_until)
    WHERE state = 'reserved' AND authorized_at IS NOT NULL;
