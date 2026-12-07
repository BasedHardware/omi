-- One normalized upload can produce several chunks. A chunk reused by a
-- second upload is still one compute and accounting key.
ALTER TABLE session_chunks ADD COLUMN upload_ids text[] COLLATE "C" NOT NULL DEFAULT '{}';
CREATE INDEX session_upload_lookup ON session_chunks USING gin (upload_ids);
CREATE INDEX session_capture_lookup ON sessions(uid,capture_start_s);
