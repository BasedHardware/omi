-- Keep installed through binary rollback. Legacy defer decrements attempts
-- while retiring an authorized reservation. A newer handler preserves attempts
-- and meters in its own CTE, so the two paths are mutually exclusive.
CREATE FUNCTION session_legacy_native_gpu_defer() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT FROM sessions s WHERE s.uid=OLD.uid
               AND s.session_id=OLD.session_id AND s.kind='native_record') THEN
        NEW.attempts := OLD.attempts;
        NEW.gpu_first_check_token := NULL;
        IF NOT COALESCE(OLD.metadata->>'funding'='byok', false) THEN
            INSERT INTO owner_usage(uid,paid_calls) VALUES (OLD.uid,1)
                ON CONFLICT(uid) DO UPDATE SET paid_calls=owner_usage.paid_calls+1;
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER session_legacy_native_gpu_defer BEFORE UPDATE OF attempts ON session_chunks
    FOR EACH ROW WHEN (OLD.route='gpu' AND OLD.state='reserved' AND OLD.authorized_at IS NOT NULL
        AND OLD.reservation IS NOT NULL AND NEW.reservation IS NULL AND NEW.state='pending'
        AND NEW.authorized_at IS NULL AND NEW.attempts=OLD.attempts-1)
    EXECUTE FUNCTION session_legacy_native_gpu_defer();

-- Legacy authorization does not populate 015. Arm only newly issued native
-- grants. Never backfill ambiguous in-flight grants or re-arm a revoked token.
CREATE FUNCTION session_legacy_native_gpu_grant() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT FROM sessions s WHERE s.uid=OLD.uid
               AND s.session_id=OLD.session_id AND s.kind='native_record') THEN
        IF OLD.gpu_first_check_token=OLD.reservation THEN
            RETURN NULL;
        END IF;
        NEW.gpu_first_check_token := NEW.reservation;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER session_legacy_native_gpu_grant BEFORE UPDATE OF authorized_at ON session_chunks
    FOR EACH ROW WHEN (OLD.route='gpu' AND OLD.state='reserved' AND OLD.authorized_at IS NULL
        AND NEW.authorized_at IS NOT NULL AND NEW.reservation=OLD.reservation
        AND (NEW.gpu_first_check_token IS DISTINCT FROM NEW.reservation
             OR OLD.gpu_first_check_token=OLD.reservation))
    EXECUTE FUNCTION session_legacy_native_gpu_grant();
