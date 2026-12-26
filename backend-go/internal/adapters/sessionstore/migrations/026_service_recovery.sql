-- Neither decision comes from upload metadata. Legacy admissions lack proof
-- that their original funding was ordinary and keep their existing terms.
SET LOCAL lock_timeout = '500ms';
ALTER TABLE session_chunks ADD COLUMN allowance_waited boolean;
ALTER TABLE session_chunks ADD COLUMN service_recovery boolean;
-- The introductory grant reserves capture duration under its own admission month.
ALTER TABLE session_chunks ADD COLUMN intro_receipt text;
-- Unlike attempts this survives refunds, vendor handoffs and replacement.
ALTER TABLE session_chunks ADD COLUMN compute_started boolean;

-- Expiry can close a whole batch in the claim statement, with no worker
-- left to settle it. Consume each failed row's outstanding receipt under
-- its row lock, including when the subscription decision was a refusal.
-- Keep the original period on a failed row for a later server reopen.
-- A missing copy gets a fresh admission instead, so clear its receipt.
CREATE FUNCTION reconcile_failed_intro() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    duration double precision := OLD.capture_end_s - OLD.capture_start_s;
BEGIN
    IF NEW.state = 'failed' THEN
        duration := -duration;
        IF NEW.allowance_deadline IS NOT NULL THEN
            NEW.intro_receipt := NULL;
        END IF;
    END IF;
    UPDATE session_audio_reservations
       SET seconds = GREATEST(0, seconds + duration)
     WHERE uid = OLD.uid AND request_key = OLD.intro_receipt AND request_key = 'intro:' || period;
    RETURN NEW;
END
$$;
CREATE TRIGGER session_failed_intro BEFORE UPDATE OF state ON session_chunks
FOR EACH ROW WHEN (OLD.intro_receipt IS NOT NULL AND (
    (OLD.state IN ('reserved', 'pending') AND NEW.state = 'failed')
    OR (OLD.state = 'failed' AND NEW.state = 'pending' AND NEW.intro_receipt IS NOT NULL)))
EXECUTE FUNCTION reconcile_failed_intro();
