-- Only the private V3 source notification sets these fields. No historical scan.
ALTER TABLE session_privacy_purges ADD COLUMN IF NOT EXISTS v3_source boolean;
ALTER TABLE session_external_receipts ADD COLUMN IF NOT EXISTS v3_original_pending boolean;
