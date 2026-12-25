ALTER TABLE sessions ADD COLUMN protection_level text COLLATE "C"
    CHECK (protection_level IN ('standard','enhanced'));
ALTER TABLE sessions ADD COLUMN first_flush_started_at timestamptz;
ALTER TABLE sessions ADD COLUMN conversation_version timestamptz;
