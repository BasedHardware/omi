-- Conversation erasure must not reset a monthly budget or the introductory
-- grant. Owner erasure already removes owner_usage, including these receipts.
CREATE TABLE session_audio_reservations (
    uid text COLLATE "C" NOT NULL REFERENCES owner_usage(uid) ON DELETE CASCADE,
    request_key text COLLATE "C" NOT NULL,
    period text COLLATE "C" NOT NULL,
    seconds double precision NOT NULL CHECK (seconds >= 0 AND seconds < 'Infinity'),
    state text NOT NULL CHECK (state IN ('processing','none','capped')),
    PRIMARY KEY (uid, request_key)
);

-- Bound the two custody gauges to outstanding work. The existing chunk order
-- index supplies the per-session retained-object probe, including failed audio.
CREATE INDEX session_unprocessed_age ON session_chunks(received_at)
    WHERE state IN ('pending','reserved') AND object_uri IS NOT NULL;
CREATE INDEX session_unlinked ON sessions(uid,session_id)
    WHERE conversation_id IS NULL AND deleted_at IS NULL;
