ALTER TABLE session_owner_privacy ADD COLUMN IF NOT EXISTS purge_staging boolean NOT NULL DEFAULT false;
ALTER TABLE session_chunks ADD COLUMN IF NOT EXISTS staging_purge_at timestamptz;
ALTER TABLE session_chunks ADD COLUMN IF NOT EXISTS staging_purge_if_refused_at timestamptz;
CREATE INDEX IF NOT EXISTS session_staging_purge_due ON session_chunks(staging_purge_at)
    WHERE staging_purge_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS session_staging_purge_if_refused ON session_chunks(uid)
    WHERE staging_purge_if_refused_at IS NOT NULL;
