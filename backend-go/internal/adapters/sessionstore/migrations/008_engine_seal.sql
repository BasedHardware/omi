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
    keys text[] COLLATE "C" NOT NULL CHECK (cardinality(keys) > 0),
    PRIMARY KEY (uid, content_id),
    CHECK (length(content_id) = 64)
);
CREATE INDEX session_external_receipts_epoch ON session_external_receipts (uid, epoch, content_id);
