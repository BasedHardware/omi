-- Match the two seed orders in compute.go. Epoch extraction on timestamptz
-- is STABLE, so use the same instant as a UTC timestamp for an immutable key.
-- Keep unauthorized reservations in the order for in-place lease recovery.
CREATE INDEX session_claim_priority ON session_chunks (
    route,
    ((EXTRACT(EPOCH FROM received_at AT TIME ZONE 'UTC') - capture_end_s <= 900
        AND NOT COALESCE(metadata->'untrusted_capture'='true'::jsonb,false))) DESC,
    (COALESCE(metadata->'fresh'='true'::jsonb,false)) DESC, received_at, chunk_key
) WHERE state IN ('pending','reserved') AND ready_at < 'infinity'
    AND allowance_deadline IS NULL AND authorized_at IS NULL;

-- DisableAmbientIdleOnly mixes capture ages within each lane.
CREATE INDEX session_claim_lane ON session_chunks (
    route, (COALESCE(metadata->'fresh'='true'::jsonb,false)) DESC, received_at, chunk_key
) WHERE state IN ('pending','reserved') AND ready_at < 'infinity'
    AND allowance_deadline IS NULL AND authorized_at IS NULL;

-- A released attempt can be exhausted even before its retry delay elapses.
CREATE INDEX session_claim_attempts ON session_chunks (route, attempts)
    WHERE state='pending' AND ready_at < 'infinity' AND allowance_deadline IS NULL;
