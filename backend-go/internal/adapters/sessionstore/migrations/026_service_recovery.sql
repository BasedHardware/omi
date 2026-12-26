-- Neither decision comes from upload metadata. Legacy admissions lack proof
-- that their original funding was ordinary and keep their existing terms.
ALTER TABLE session_chunks ADD COLUMN recovery_eligible boolean;
ALTER TABLE session_chunks ADD COLUMN service_recovery boolean;
-- The introductory grant reserves capture duration under its own admission month.
ALTER TABLE session_chunks ADD COLUMN intro_receipt text;
