-- Only new native GPU grants can prove that no dispatch check has succeeded.
-- NULL includes legacy grants and any dispatch whose outcome may be unknown.
ALTER TABLE session_chunks ADD COLUMN gpu_first_check_token text;
