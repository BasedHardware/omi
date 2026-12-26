-- A journal-only revocation must never tombstone an adjacent ordinary session.
ALTER TABLE sessions ADD COLUMN journal_generation bigint;
