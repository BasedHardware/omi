-- Soniox file and transcription paths awaiting a confirmed DELETE. Rows carry
-- no owner so tenant erasure cannot drop the duty to remove the vendor copy.
-- retry_at starts past the vendor lease, so a sweep never races a live pass.
CREATE TABLE soniox_staging (
    path text COLLATE "C" PRIMARY KEY
        CHECK (path ~ '^/(files|transcriptions)/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
    retry_at timestamptz NOT NULL
);
CREATE INDEX soniox_staging_due ON soniox_staging(retry_at);

-- A result's session revision is assigned under the same lock as flush.
ALTER TABLE session_chunks ADD COLUMN result_revision bigint;
