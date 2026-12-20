-- Read-only grants for apid's synchttp-receipts-wait unit on the Go Batch queue database.
-- Everything here is SELECT or EXECUTE of a function that only reads; no DML, no sequence,
-- no default privileges. The operator creates the login and its password first, then, as
-- the owner of the tables:
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -v role=<login> -v database=<db> -v schema=<queue schema, usually public> -f apid-reader-grants.sql
--
-- Idempotent: granting a held privilege changes nothing. cmd/apid TestReaderGrants applies
-- this file to a fresh NOSUPERUSER login and runs the unit's reads as it.

GRANT CONNECT ON DATABASE :"database" TO :"role";
GRANT USAGE ON SCHEMA :"schema" TO :"role";

-- Startup schema check (sessionstore.Store.Ready): the migration checksums, and a probe of
-- session_publication_targets, a SQL function that reads as its caller.
GRANT SELECT ON TABLE :"schema".schema_sessionstore TO :"role";
GRANT EXECUTE ON FUNCTION :"schema".session_publication_targets(timestamptz, integer) TO :"role";
GRANT SELECT ON TABLE :"schema".session_owner_privacy, :"schema".session_privacy_purges TO :"role";

-- Tenant scope (queue.Store.Tenant): queue_acquire_tenant takes a shared advisory lock and
-- reads the erasure list and its salt as its caller.
GRANT EXECUTE ON FUNCTION :"schema".queue_acquire_tenant(text) TO :"role";
GRANT SELECT ON TABLE :"schema".queue_erasure, :"schema".queue_settings TO :"role";

-- Session status (sessionstore.Store.Status) and the shared poller (sessionstore.Store.Finished).
GRANT SELECT ON TABLE :"schema".session_chunks, :"schema".sessions, :"schema".queue_tenants TO :"role";
