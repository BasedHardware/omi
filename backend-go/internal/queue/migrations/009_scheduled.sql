-- On populated queues add the nullable column first and build the index
-- CONCURRENTLY outside a transaction. NULL leaves the old schedule intact.
ALTER TABLE queue_tenants ADD COLUMN IF NOT EXISTS scheduled boolean DEFAULT false;
DO $migration$
BEGIN
    IF to_regclass('queue_tenants_scheduled') IS NULL THEN
        IF EXISTS (SELECT FROM queue_tenants) THEN
            RAISE EXCEPTION 'build queue_tenants_scheduled concurrently before migrating';
        END IF;
        CREATE INDEX queue_tenants_scheduled ON queue_tenants (last_claim, uid)
            WHERE scheduled IS NOT FALSE;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_index WHERE indexrelid='queue_tenants_scheduled'::regclass
        AND indrelid='queue_tenants'::regclass AND indisvalid AND indisready
        AND pg_get_expr(indpred,indrelid)='(scheduled IS NOT FALSE)'
        AND pg_get_indexdef(indexrelid,1,true)='last_claim'
        AND pg_get_indexdef(indexrelid,2,true)='uid') THEN
        RAISE EXCEPTION 'invalid queue_tenants_scheduled index';
    END IF;
END
$migration$;

-- A funding hold still counts as work. Restoring its timer never needs
-- to lock a tenant while holding a batch of job locks.
CREATE FUNCTION queue_schedule_tenant() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'DELETE' AND NEW.outcome IS NULL THEN
        PERFORM FROM queue_tenants WHERE uid=NEW.uid FOR KEY SHARE;
        UPDATE queue_tenants SET scheduled=true WHERE uid=NEW.uid AND scheduled IS FALSE;
    ELSIF current_setting('transaction_isolation') = 'read committed' THEN
        -- A busy tenant can remain in the index. Never wait in reverse lock
        -- order. Check for work in a fresh snapshot after locking the owner.
        PERFORM FROM queue_tenants WHERE uid=OLD.uid FOR UPDATE SKIP LOCKED;
        IF FOUND THEN
            UPDATE queue_tenants SET scheduled=false WHERE uid=OLD.uid AND scheduled IS TRUE
            AND NOT EXISTS (SELECT FROM queue_jobs WHERE uid=OLD.uid AND outcome IS NULL);
        END IF;
    END IF;
    RETURN NULL;
END
$$;
-- Erasure cascades from a function with a restricted search path.
DO $migration$
BEGIN
    EXECUTE format('ALTER FUNCTION queue_schedule_tenant() SET search_path=pg_catalog,%I,pg_temp',current_schema());
END
$migration$;
CREATE TRIGGER queue_schedule_insert AFTER INSERT ON queue_jobs
    FOR EACH ROW WHEN (NEW.outcome IS NULL) EXECUTE FUNCTION queue_schedule_tenant();
CREATE TRIGGER queue_schedule_update AFTER UPDATE OF outcome ON queue_jobs
    FOR EACH ROW WHEN ((OLD.outcome IS NULL) <> (NEW.outcome IS NULL)) EXECUTE FUNCTION queue_schedule_tenant();
CREATE TRIGGER queue_schedule_delete AFTER DELETE ON queue_jobs
    FOR EACH ROW WHEN (OLD.outcome IS NULL) EXECUTE FUNCTION queue_schedule_tenant();
