-- A conversation purge removes chunks before the edge may have polled.
-- Keep only aggregate evidence on the existing owner-scoped receipt.
ALTER TABLE session_external_receipts ADD COLUMN purged_count integer;
ALTER TABLE session_external_receipts ADD COLUMN purged_unprojected boolean;
ALTER TABLE session_external_receipts ADD COLUMN purged_journal_seconds double precision;
ALTER TABLE session_external_receipts ADD COLUMN purged_hold_seconds double precision;

-- A later dirty revision must not undo proof of an earlier flush.
-- Zero indicates a result that arrived after the deletion fence.
ALTER TABLE session_chunks ADD COLUMN backfill_revision bigint;
