ALTER TABLE session_owner_privacy ADD COLUMN IF NOT EXISTS purge_staging boolean NOT NULL DEFAULT false;
ALTER TABLE session_chunks ADD COLUMN IF NOT EXISTS staging_purge_at timestamptz;
CREATE INDEX IF NOT EXISTS session_staging_purge_due ON session_chunks(staging_purge_at)
    WHERE staging_purge_at IS NOT NULL;
