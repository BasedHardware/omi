-- Every identity and parent edge is scoped to the authenticated owner.
CREATE TABLE sessions (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    session_id text COLLATE "C" NOT NULL,
    conversation_id text COLLATE "C",
    live boolean NOT NULL DEFAULT false,
    capture_start_s double precision NOT NULL CHECK (capture_start_s > '-Infinity' AND capture_start_s < 'Infinity'),
    capture_end_s double precision NOT NULL CHECK (capture_end_s > '-Infinity' AND capture_end_s < 'Infinity'),
    last_chunk_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    dirty_since timestamptz,
    last_result_at timestamptz,
    revision bigint NOT NULL DEFAULT 0,
    flushed bigint NOT NULL DEFAULT 0 CHECK (flushed >= 0 AND flushed <= revision),
    initialize_started_at timestamptz,
    deleted_at timestamptz,
    summary_at timestamptz,
    PRIMARY KEY (uid, session_id),
    UNIQUE (uid, conversation_id),
    CHECK (capture_end_s >= capture_start_s),
    CHECK ((dirty_since IS NULL) = (revision = flushed))
);
CREATE INDEX session_flush_due ON sessions (dirty_since, last_result_at)
    WHERE deleted_at IS NULL AND dirty_since IS NOT NULL;
CREATE INDEX session_idle ON sessions (last_chunk_at) WHERE deleted_at IS NULL AND summary_at IS NULL;

CREATE TABLE session_chunks (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    chunk_key text COLLATE "C" NOT NULL,
    session_id text COLLATE "C",
    capture_start_s double precision NOT NULL CHECK (capture_start_s > '-Infinity' AND capture_start_s < 'Infinity'),
    capture_end_s double precision NOT NULL CHECK (capture_end_s > '-Infinity' AND capture_end_s < 'Infinity'),
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    state text COLLATE "C" NOT NULL CHECK (state IN ('silent','pending','reserved','complete','failed')),
    route text COLLATE "C" CHECK (route IN ('gpu','modulate','soniox')),
    object_uri text,
    object_generation bigint CHECK (object_generation > 0),
    metadata jsonb,
    result jsonb,
    reservation text COLLATE "C",
    reserved_at timestamptz,
    lease_until timestamptz,
    settled_at timestamptz,
    speech_seconds double precision NOT NULL DEFAULT 0
        CHECK (speech_seconds >= 0 AND speech_seconds < 'Infinity'),
    paid boolean NOT NULL DEFAULT false,
    PRIMARY KEY (uid, chunk_key),
    FOREIGN KEY (uid, session_id) REFERENCES sessions ON DELETE CASCADE,
    CHECK (capture_end_s >= capture_start_s),
    CHECK ((session_id IS NULL) = (state = 'silent')),
    CHECK ((object_uri IS NULL) = (object_generation IS NULL)),
    CHECK ((reservation IS NULL) = (reserved_at IS NULL)),
    CHECK ((state = 'reserved') = (lease_until IS NOT NULL))
);
CREATE INDEX session_chunks_order ON session_chunks (uid, session_id, capture_start_s, chunk_key);
CREATE INDEX session_chunks_pull ON session_chunks (route, received_at, chunk_key) WHERE state = 'pending';

CREATE TABLE owner_usage (
    uid text COLLATE "C" PRIMARY KEY REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    speech_seconds double precision NOT NULL DEFAULT 0 CHECK (speech_seconds >= 0 AND speech_seconds < 'Infinity'),
    paid_calls bigint NOT NULL DEFAULT 0 CHECK (paid_calls >= 0)
);
