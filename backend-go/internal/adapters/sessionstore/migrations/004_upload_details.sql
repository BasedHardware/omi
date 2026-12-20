ALTER TABLE session_chunks ADD COLUMN upload_details jsonb NOT NULL DEFAULT '{}';
