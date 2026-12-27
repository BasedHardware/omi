SET LOCAL lock_timeout = '400ms';
SET LOCAL statement_timeout = '5s';
-- A negative acknowledgement outlives multipart staging and engine handback.
CREATE TABLE session_backfill_closures (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    content_id text COLLATE "C" NOT NULL,
    handle text COLLATE "C" NOT NULL,
    PRIMARY KEY (uid, content_id, handle)
);

-- The tenant row orders close with every existing uploader. Keep enforcement
-- here so even a rollback using the original INSERT ... ON CONFLICT and
-- multipart UPDATE paths must honor a durable close. No receipt backfill.
-- Bind the table at install time; upload-only roles need no new table grants.
DO $ddl$
BEGIN
    EXECUTE format($fn$
        CREATE FUNCTION check_backfill_closure() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $body$
        BEGIN
            IF EXISTS (SELECT FROM %1$I.session_backfill_closures
                       WHERE uid = NEW.uid AND content_id = NEW.content_id AND handle = NEW.handle) THEN
                RAISE EXCEPTION 'backfill attempt closed' USING ERRCODE = '23514',
                    CONSTRAINT = 'session_backfill_not_closed';
            END IF;
            RETURN NEW;
        END
        $body$
    $fn$, current_schema());
END
$ddl$;

REVOKE ALL ON FUNCTION check_backfill_closure() FROM PUBLIC;

CREATE TRIGGER session_backfill_not_closed
    BEFORE INSERT OR UPDATE OF committed ON session_external_receipts
    FOR EACH ROW EXECUTE FUNCTION check_backfill_closure();
