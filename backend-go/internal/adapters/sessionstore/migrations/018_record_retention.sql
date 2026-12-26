-- A writer can arrive before the first upload. Never infer "open" from
-- a missing fence, including for sessions admitted by older workers.
CREATE TABLE session_record_retention (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    conversation_id text COLLATE "C" NOT NULL,
    generation bigint NOT NULL DEFAULT 1 CHECK (generation > 0),
    blocked boolean NOT NULL,
    operation_at timestamptz,
    preimage text,
    PRIMARY KEY (uid, conversation_id),
    CHECK ((operation_at IS NULL) = (preimage IS NULL))
);

-- Expiry can settle a bill without proving that dispatch stopped.
ALTER TABLE session_chunks ADD COLUMN retention_generation bigint;
ALTER TABLE session_chunks ADD COLUMN retention_ambiguous boolean;
