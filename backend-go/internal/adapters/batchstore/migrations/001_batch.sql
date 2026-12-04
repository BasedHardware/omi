-- Batch coordination only. The queue still owns claims, attempts and wake times.
-- Each tenant table has its own cascade, including tables with batch parent keys.
CREATE TABLE batch_owners (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    engine_epoch bigint NOT NULL CHECK (engine_epoch > 0),
    log_sequence bigint NOT NULL CHECK (log_sequence >= 0),
    log_tail text COLLATE "C" NOT NULL,
    watermark_at_s double precision,
    watermark_unit text COLLATE "C",
    projected_sequence bigint NOT NULL CHECK (projected_sequence BETWEEN 0 AND log_sequence),
    -- Immutable copy for an idempotent transfer retry after the live head advances.
    seed jsonb NOT NULL,
    erased_generation bigint NOT NULL DEFAULT 0 CHECK (erased_generation >= 0),
    PRIMARY KEY (uid, engine_epoch),
    CHECK ((watermark_at_s IS NULL) = (watermark_unit IS NULL))
);

CREATE TABLE batch_uploads (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    engine_epoch bigint NOT NULL,
    upload_id text COLLATE "C" NOT NULL,
    content_id text COLLATE "C",
    envelope_digest text COLLATE "C" NOT NULL CHECK (envelope_digest <> ''),
    privacy_generation bigint NOT NULL CHECK (privacy_generation >= 0),
    unit_count integer NOT NULL CHECK (unit_count BETWEEN 1 AND 128),
    state text COLLATE "C" NOT NULL CHECK (state IN ('binding', 'admitted', 'fenced')),
    accepted_at timestamptz,
    PRIMARY KEY (uid, engine_epoch, upload_id),
    UNIQUE (uid, engine_epoch, content_id),
    FOREIGN KEY (uid, engine_epoch) REFERENCES batch_owners ON DELETE CASCADE
);

CREATE TABLE batch_units (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    engine_epoch bigint NOT NULL,
    unit_id text COLLATE "C" NOT NULL,
    upload_id text COLLATE "C" NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    -- Postgres float8 is binary64. A timestamp would round Python capture positions.
    capture_at_s double precision NOT NULL
        CHECK (capture_at_s > '-Infinity'::double precision AND capture_at_s < 'Infinity'::double precision),
    privacy_generation bigint NOT NULL CHECK (privacy_generation >= 0),
    conversation_ids text[] COLLATE "C" NOT NULL,
    -- Immutable admission facts and references. Actual speech/audio stays off SQL.
    envelope jsonb NOT NULL,
    initial_state text COLLATE "C" NOT NULL,
    initial_result jsonb,
    reason text COLLATE "C" NOT NULL,
    state text COLLATE "C" NOT NULL CHECK (state IN
        ('binding', 'pending', 'result_ready', 'committed', 'held', 'dead', 'expired_unfunded', 'fenced')),
    result jsonb,
    ready_at timestamptz,
    head_since timestamptz,
    log_sequence bigint,
    previous_unit text COLLATE "C",
    late_capture boolean,
    committed_at timestamptz,
    -- Grants are usable only with the queue's current token, under the same owner/generation.
    grant_token bigint,
    compute_grant jsonb,
    PRIMARY KEY (uid, engine_epoch, unit_id),
    UNIQUE (uid, engine_epoch, upload_id, ordinal),
    UNIQUE (uid, engine_epoch, log_sequence),
    FOREIGN KEY (uid, engine_epoch, upload_id) REFERENCES batch_uploads ON DELETE CASCADE,
    CHECK ((state = 'committed') = (log_sequence IS NOT NULL)),
    CHECK ((log_sequence IS NULL) = (committed_at IS NULL)),
    CHECK (state NOT IN ('result_ready', 'committed') OR result IS NOT NULL),
    CHECK ((grant_token IS NULL) = (compute_grant IS NULL))
);
CREATE INDEX batch_units_pending ON batch_units (uid, engine_epoch, capture_at_s, unit_id)
    WHERE state IN ('binding', 'pending', 'result_ready');
CREATE INDEX batch_units_conversations ON batch_units USING gin (conversation_ids);

CREATE TABLE batch_artifacts (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    engine_epoch bigint NOT NULL,
    unit_id text COLLATE "C" NOT NULL,
    object_ref text COLLATE "C" NOT NULL,
    generation bigint NOT NULL CHECK (generation > 0),
    kind text COLLATE "C" NOT NULL CHECK (kind IN ('input', 'archive', 'result')),
    privacy_generation bigint NOT NULL CHECK (privacy_generation >= 0),
    cleanup_after timestamptz, -- NULL retains the bytes while no cleanup is authorized.
    deleted_at timestamptz,
    PRIMARY KEY (uid, engine_epoch, unit_id, object_ref, generation, kind),
    FOREIGN KEY (uid, engine_epoch, unit_id) REFERENCES batch_units ON DELETE CASCADE
);
CREATE INDEX batch_artifacts_due ON batch_artifacts (uid, engine_epoch, cleanup_after, unit_id)
    WHERE cleanup_after IS NOT NULL AND deleted_at IS NULL;

CREATE TABLE batch_paid_operations (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    engine_epoch bigint NOT NULL,
    unit_id text COLLATE "C" NOT NULL,
    operation text COLLATE "C" NOT NULL,
    vendor text COLLATE "C" NOT NULL,
    state text COLLATE "C" NOT NULL CHECK (state IN ('reserved', 'committed', 'refused')),
    reserved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    settled_at timestamptz,
    receipt jsonb,
    PRIMARY KEY (uid, engine_epoch, operation),
    FOREIGN KEY (uid, engine_epoch, unit_id) REFERENCES batch_units ON DELETE CASCADE,
    CHECK ((state = 'reserved') = (settled_at IS NULL)),
    CHECK ((state = 'committed') = (receipt IS NOT NULL))
);
CREATE INDEX batch_paid_operations_unit ON batch_paid_operations (uid, engine_epoch, unit_id);

-- Scoped erasure retains only a hashed identity. The owner row carries the generation floor.
CREATE TABLE batch_erase_fences (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    engine_epoch bigint NOT NULL,
    kind text COLLATE "C" NOT NULL CHECK (kind IN ('conversation', 'owner_cancel')),
    subject_hash bytea NOT NULL,
    privacy_generation bigint NOT NULL CHECK (privacy_generation >= 0),
    PRIMARY KEY (uid, engine_epoch, kind, subject_hash),
    FOREIGN KEY (uid, engine_epoch) REFERENCES batch_owners ON DELETE CASCADE
);

-- Preserve the ordering edge on scoped erasure after the unit and receipts are gone.
CREATE TABLE batch_erased_log (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    engine_epoch bigint NOT NULL,
    log_sequence bigint NOT NULL,
    unit_id text COLLATE "C" NOT NULL,
    previous_unit text COLLATE "C" NOT NULL,
    PRIMARY KEY (uid, engine_epoch, log_sequence),
    FOREIGN KEY (uid, engine_epoch) REFERENCES batch_owners ON DELETE CASCADE
);
