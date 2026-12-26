-- Keep the last sealed epoch even if there are no session rows left.
CREATE TABLE session_engine_seals (
    uid text COLLATE "C" PRIMARY KEY REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    sealed_through bigint NOT NULL CHECK (sealed_through > 0)
);

-- External uploads retain the raw sync bundle identity for cross-engine replay.
CREATE TABLE session_external_receipts (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    content_id text COLLATE "C" NOT NULL,
    epoch bigint NOT NULL CHECK (epoch > 0),
    handle text COLLATE "C" NOT NULL,
    cancelled boolean NOT NULL DEFAULT false,
    committed boolean NOT NULL DEFAULT false,
    keys text[] COLLATE "C" NOT NULL CHECK (cardinality(keys) > 0),
    PRIMARY KEY (uid, content_id, epoch),
    CHECK (length(content_id) = 64)
);
CREATE INDEX session_external_receipts_epoch ON session_external_receipts (uid, epoch, content_id);

-- A multipart part is staged in SQL before the complete manifest acquires
-- session custody. Rollback can discard this state without discarding a receipt.
CREATE TABLE session_external_parts (
    uid text COLLATE "C" NOT NULL,
    content_id text COLLATE "C" NOT NULL,
    epoch bigint NOT NULL,
    chunk_key text COLLATE "C" NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    payload jsonb NOT NULL,
    PRIMARY KEY (uid, content_id, epoch, chunk_key),
    FOREIGN KEY (uid, content_id, epoch) REFERENCES session_external_receipts(uid, content_id, epoch) ON DELETE CASCADE
);
CREATE INDEX session_external_parts_chunk ON session_external_parts (uid, chunk_key);
CREATE INDEX session_external_parts_age ON session_external_parts (created_at);
