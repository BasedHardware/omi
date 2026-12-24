-- Preserve how to interpret the existing range after the source sessions
-- are gone. NULL is a legacy or mixed range with no proof of either shape.
ALTER TABLE session_privacy_purges ADD COLUMN IF NOT EXISTS capture_trimmed boolean;
