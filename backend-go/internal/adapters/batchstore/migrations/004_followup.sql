ALTER TABLE batch_units ADD COLUMN suppressed_parts integer[] NOT NULL DEFAULT '{}';
