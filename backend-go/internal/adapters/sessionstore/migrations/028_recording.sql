-- Manual migration. Only workerd folds observations into this shadow projection.
CREATE TABLE recordings (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    span_id text COLLATE "C" NOT NULL CHECK (span_id <> ''),
    origin_id text COLLATE "C" NOT NULL,
    conversation_id text COLLATE "C" NOT NULL,
    session_id text COLLATE "C" NOT NULL DEFAULT '',
    capture_start_s double precision NOT NULL DEFAULT 0,
    capture_end_s double precision NOT NULL DEFAULT 0,
    CHECK (capture_start_s > '-Infinity' AND capture_end_s < 'Infinity' AND capture_end_s >= capture_start_s),
    engine text NOT NULL CHECK (engine IN ('go','python')),
    state text NOT NULL CHECK (state IN ('open','sealed','transcribing','held','words_saved','visible','silent','no_audio','failed','erased')),
    owner_retries smallint NOT NULL DEFAULT 0 CHECK (owner_retries BETWEEN 0 AND 2),
    audio_bytes bigint NOT NULL DEFAULT 0 CHECK (audio_bytes >= 0),
    parts_rev bigint NOT NULL DEFAULT 0 CHECK (parts_rev >= 0),
    words_rev bigint NOT NULL DEFAULT 0 CHECK (words_rev >= 0),
    shown_rev bigint NOT NULL DEFAULT 0 CHECK (shown_rev BETWEEN 0 AND words_rev),
    reason text NOT NULL DEFAULT '',
    observed_at timestamptz NOT NULL,
    deadline_at timestamptz,
    PRIMARY KEY (uid,span_id),
    CHECK (state <> 'visible' OR (shown_rev = words_rev AND words_rev > 0)),
    CHECK (state <> 'words_saved' OR words_rev > 0),
    CHECK (state <> 'no_audio' OR audio_bytes = 0),
    CHECK (state <> 'failed' OR reason <> ''),
    CHECK ((state IN ('open','sealed','transcribing','held','words_saved')) = (deadline_at IS NOT NULL))
);
CREATE INDEX recordings_origin ON recordings(uid,origin_id,capture_start_s);
CREATE INDEX recordings_due ON recordings(deadline_at,uid,span_id) WHERE deadline_at IS NOT NULL;

-- Only Firestore outbox deliveries need this receipt. Session publication has a revision.
CREATE TABLE recording_facts_applied (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    fact_id text COLLATE "C" NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (uid,fact_id)
);
CREATE INDEX recording_facts_gc ON recording_facts_applied(applied_at);
