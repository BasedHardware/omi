-- Never taken from upload metadata. NULL is undecided, false preserves owner-funded holds.
ALTER TABLE session_chunks ADD COLUMN service_recovery boolean;
