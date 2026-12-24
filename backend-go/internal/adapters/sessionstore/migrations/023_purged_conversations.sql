-- The backend erases an owner's held original only when it can date every deletion that removed
-- a part. One entry per purged part, so a receipt from before this column is visibly incomplete.
-- Nullable: an older worker neither reads nor writes it.
ALTER TABLE session_external_receipts ADD COLUMN purged_conversations jsonb;
