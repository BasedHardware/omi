-- queue_erase_tenant deletes the tenant and these rows in the same transaction.
CREATE TABLE shadow_units (
    owner text NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    unit text NOT NULL,
    content_key text NOT NULL,
    capture_at_py double precision,
    duration_py double precision,
    python_updated_at timestamptz,
    admitted_at timestamptz NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('admitted','replayed','input_incomplete','deleting')),
    PRIMARY KEY (owner, unit)
);
CREATE INDEX shadow_units_age ON shadow_units (admitted_at);

CREATE TABLE shadow_go_decisions (
    owner text NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    unit text NOT NULL,
    operation text NOT NULL,
    result_digest bytea NOT NULL CHECK (octet_length(result_digest) = 32),
    decision text NOT NULL CHECK (decision = 'stored'),
    cause text NOT NULL,
    done_at timestamptz NOT NULL,
    go_seq bigint GENERATED ALWAYS AS IDENTITY,
    PRIMARY KEY (owner, unit)
);
CREATE INDEX shadow_go_decisions_age ON shadow_go_decisions (done_at);

-- Job and result snapshots can arrive separately. Source clocks are independent.
CREATE TABLE python_observations (
    owner text NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    unit text NOT NULL,
    state text,
    route text,
    attempt integer,
    vendor_attempts integer,
    held boolean,
    held_speech double precision,
    job_exists boolean,
    log_sequence bigint,
    previous text,
    late boolean,
    committed_at double precision,
    result_exists boolean,
    update_time timestamptz NOT NULL,
    read_at timestamptz NOT NULL,
    observation_seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY
);
CREATE INDEX python_observations_owner_unit ON python_observations
    (owner, unit, update_time DESC, observation_seq DESC);
CREATE INDEX python_observations_age ON python_observations (read_at);

CREATE TABLE shadow_cursors (
    owner text PRIMARY KEY REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    cursor timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX shadow_cursors_age ON shadow_cursors (updated_at);

CREATE TABLE shadow_ledger (
    owner text NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    content_key text NOT NULL,
    usage_seconds double precision,
    expected_units integer NOT NULL CHECK (expected_units >= 0),
    update_time timestamptz NOT NULL,
    PRIMARY KEY (owner, content_key)
);
CREATE INDEX shadow_ledger_age ON shadow_ledger (update_time);
