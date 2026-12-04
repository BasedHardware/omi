-- The singleton serializes quota admissions across owners. Quota is counted
-- from active groups under this lock so a tenant cascade cannot leak quota.
CREATE TABLE batchreuse_coalesce_readiness (
    singleton boolean PRIMARY KEY CHECK (singleton),
    last_healthy_scan timestamptz,
    extended_readers_until timestamptz
);
INSERT INTO batchreuse_coalesce_readiness(singleton) VALUES (true);

CREATE TABLE batchreuse_coalesce_groups (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    engine_epoch bigint NOT NULL,
    group_id text COLLATE "C" NOT NULL,
    compatibility_key text COLLATE "C" NOT NULL,
    target_id text COLLATE "C" NOT NULL,
    privacy_generation bigint NOT NULL CHECK (privacy_generation >= 0),
    state text COLLATE "C" NOT NULL CHECK (state IN ('holding', 'sealed', 'done')),
    profile text COLLATE "C" NOT NULL CHECK (profile IN ('legacy', 'extended_v2')),
    window_us bigint NOT NULL CHECK (window_us BETWEEN 60000000 AND 900000000),
    first_accepted_at timestamptz NOT NULL,
    release_by timestamptz NOT NULL,
    scan_at timestamptz NOT NULL,
    drain_mode text COLLATE "C" CHECK (drain_mode IN ('merged', 'individual')),
    token text COLLATE "C",
    lease_until timestamptz,
    quota_released boolean NOT NULL DEFAULT false,
    expires_at timestamptz,
    PRIMARY KEY (uid, engine_epoch, group_id),
    FOREIGN KEY (uid, engine_epoch) REFERENCES batch_owners ON DELETE CASCADE,
    CHECK ((state='sealed') = (token IS NOT NULL AND lease_until IS NOT NULL)),
    CHECK ((state='done') = quota_released)
);
CREATE INDEX batchreuse_coalesce_active ON batchreuse_coalesce_groups (uid, scan_at) WHERE NOT quota_released;
CREATE INDEX batchreuse_coalesce_due ON batchreuse_coalesce_groups (scan_at, uid, engine_epoch, group_id) WHERE NOT quota_released;

CREATE TABLE batchreuse_coalesce_heads (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    engine_epoch bigint NOT NULL,
    compatibility_key text COLLATE "C" NOT NULL,
    group_id text COLLATE "C" NOT NULL,
    PRIMARY KEY (uid, engine_epoch, compatibility_key),
    FOREIGN KEY (uid, engine_epoch, group_id) REFERENCES batchreuse_coalesce_groups ON DELETE CASCADE
);

CREATE TABLE batchreuse_coalesce_members (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    engine_epoch bigint NOT NULL,
    group_id text COLLATE "C" NOT NULL,
    content_id text COLLATE "C" NOT NULL,
    upload_id text COLLATE "C" NOT NULL,
    subjects text[] COLLATE "C" NOT NULL,
    accepted_at timestamptz NOT NULL,
    ledger_bound boolean NOT NULL DEFAULT false,
    lane text COLLATE "C" NOT NULL,
    priority smallint NOT NULL CHECK (priority BETWEEN 0 AND 2),
    source_id text COLLATE "C" NOT NULL,
    pack_uri text NOT NULL,
    pack_generation bigint NOT NULL CHECK (pack_generation > 0),
    argument_bytes integer NOT NULL,
    raw_bytes integer NOT NULL,
    encoded_bytes integer NOT NULL,
    filename_digests text[] NOT NULL,
    capture_start double precision NOT NULL,
    capture_end double precision NOT NULL,
    capture_seconds double precision NOT NULL,
    source_frames bigint NOT NULL,
    original_units integer NOT NULL,
    language text NOT NULL,
    entitlement text NOT NULL,
    policy_id text NOT NULL,
    frozen_policy jsonb NOT NULL,
    target_upload_id text COLLATE "C",
    PRIMARY KEY (uid, engine_epoch, content_id),
    UNIQUE (uid, engine_epoch, upload_id),
    FOREIGN KEY (uid, engine_epoch, group_id) REFERENCES batchreuse_coalesce_groups ON DELETE CASCADE
);
CREATE INDEX batchreuse_coalesce_group_members ON batchreuse_coalesce_members (uid, engine_epoch, group_id, capture_start, content_id);
CREATE INDEX batchreuse_coalesce_subjects ON batchreuse_coalesce_members USING gin (subjects);

CREATE TABLE batchreuse_source_keys (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    engine_epoch bigint NOT NULL,
    unit_id text COLLATE "C" NOT NULL,
    source_key text COLLATE "C" NOT NULL,
    PRIMARY KEY (uid, engine_epoch, unit_id),
    FOREIGN KEY (uid, engine_epoch, unit_id) REFERENCES batch_units ON DELETE CASCADE
);

CREATE TABLE batchreuse_source_primaries (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    engine_epoch bigint NOT NULL,
    source_key text COLLATE "C" NOT NULL,
    unit_id text COLLATE "C" NOT NULL,
    privacy_generation bigint NOT NULL CHECK (privacy_generation >= 0),
    complete boolean NOT NULL,
    expires_at timestamptz NOT NULL,
    dependencies text[] COLLATE "C" NOT NULL,
    projection jsonb NOT NULL,
    parts jsonb NOT NULL,
    PRIMARY KEY (uid, engine_epoch, source_key),
    FOREIGN KEY (uid, engine_epoch, unit_id) REFERENCES batch_units ON DELETE CASCADE
);
CREATE INDEX batchreuse_source_primary_dependencies ON batchreuse_source_primaries USING gin (dependencies);

CREATE TABLE batchreuse_source_aliases (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    engine_epoch bigint NOT NULL,
    unit_id text COLLATE "C" NOT NULL,
    source_key text COLLATE "C" NOT NULL,
    version integer NOT NULL CHECK (version = 1),
    canonical_unit text COLLATE "C" NOT NULL,
    marker_receipt jsonb NOT NULL,
    dependencies text[] COLLATE "C" NOT NULL,
    PRIMARY KEY (uid, engine_epoch, unit_id),
    FOREIGN KEY (uid, engine_epoch, unit_id) REFERENCES batch_units ON DELETE CASCADE,
    FOREIGN KEY (uid, engine_epoch, canonical_unit) REFERENCES batch_units ON DELETE CASCADE
);

-- Audio and marker uploads are reserved before preparation owns the unit.
CREATE TABLE batchreuse_source_stages (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    engine_epoch bigint NOT NULL,
    unit_id text COLLATE "C" NOT NULL,
    upload_id text COLLATE "C" NOT NULL,
    privacy_generation bigint NOT NULL CHECK (privacy_generation >= 0),
    dependencies text[] COLLATE "C" NOT NULL,
    kind text COLLATE "C" NOT NULL CHECK (kind IN ('input', 'result')),
    object_ref text NOT NULL,
    generation bigint NOT NULL CHECK (generation > 0),
    PRIMARY KEY (uid, engine_epoch, unit_id, kind, object_ref, generation),
    FOREIGN KEY (uid, engine_epoch) REFERENCES batch_owners ON DELETE CASCADE
);
