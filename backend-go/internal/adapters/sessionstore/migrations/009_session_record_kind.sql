-- Native recordings and WAL settlements share the session log with external
-- uploads. Every existing row is an external upload. Only native recordings
-- carry a Finish; only record lanes carry sealed ranges.
ALTER TABLE sessions
    ADD COLUMN kind text COLLATE "C" NOT NULL DEFAULT 'external_upload'
        CHECK (kind IN ('external_upload','native_record','wal')),
    ADD COLUMN record_ranges jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(record_ranges) = 'array'),
    ADD COLUMN finish jsonb CHECK (finish IS NULL OR jsonb_typeof(finish) = 'object'),
    ADD COLUMN finished_at timestamptz,
    ADD CHECK (kind <> 'external_upload' OR record_ranges = '[]'),
    ADD CHECK (kind = 'native_record' OR finish IS NULL),
    ADD CHECK (finished_at IS NULL OR finish IS NOT NULL);

ALTER TABLE session_chunks
    ADD COLUMN kind text COLLATE "C" NOT NULL DEFAULT 'external_upload'
        CHECK (kind IN ('external_upload','native_record','wal'));
