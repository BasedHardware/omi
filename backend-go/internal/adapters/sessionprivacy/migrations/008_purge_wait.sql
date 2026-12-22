-- Why an unfinished cleanup is waiting, for the backlog metric, and when to retry a staged part.
-- Nullable built-in columns: workers without this change ignore them.
ALTER TABLE session_privacy_purges ADD COLUMN IF NOT EXISTS wait_reason text;
ALTER TABLE session_chunks ADD COLUMN IF NOT EXISTS staging_wait_reason text;
-- When a chunk's cleanup first came due. Each retry moves staging_purge_at.
ALTER TABLE session_chunks ADD COLUMN IF NOT EXISTS staging_wait_since timestamptz;
ALTER TABLE session_external_parts ADD COLUMN IF NOT EXISTS retry_at timestamptz;
ALTER TABLE session_external_parts ADD COLUMN IF NOT EXISTS wait_reason text;
-- Transcript text that a refusal took out of publication, as an array of chunk_key and result.
-- Nothing publishes from here. The cleanup erases it after it reads the owner's legal hold.
ALTER TABLE session_owner_privacy ADD COLUMN IF NOT EXISTS withheld_text jsonb;
ALTER TABLE session_owner_privacy ADD COLUMN IF NOT EXISTS withheld_since timestamptz;
ALTER TABLE session_owner_privacy ADD COLUMN IF NOT EXISTS withheld_retry_at timestamptz;
ALTER TABLE session_owner_privacy ADD COLUMN IF NOT EXISTS withheld_wait_reason text;
