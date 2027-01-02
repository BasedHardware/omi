-- Admission grants for apid's synchttp-upload unit on the Go Batch queue database. Apply
-- apid-reader-grants.sql first: this file adds only what the upload path needs beyond it.
-- No sequence, no function beyond the reader file's, no TRUNCATE, no REFERENCES, no TRIGGER,
-- no default privileges. UPDATE is granted per column, on the columns the path writes. The
-- only DELETE is on session_external_parts, the staging rows a manifest commit retires.
-- The operator applies it, as the owner of the tables, after the reader file:
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -v role=<login> -v schema=<queue schema, usually public> -f apid-upload-grants.sql
--
-- Idempotent: granting a held privilege changes nothing. cmd/apid TestUploadGrants applies
-- both files to a fresh NOSUPERUSER login and runs the unit's startup check and admissions
-- as it.

-- Startup (cmd/apid/syncupload.go openUploads -> sessionprivacy.Store.Ready) also reads the
-- refresh table the reader file leaves out.
GRANT SELECT ON TABLE :"schema".session_privacy_refresh TO :"role";

-- Ownership lookups:
--   sessionprivacy.Store.DiscardUncommitted (syncintake.Store.Submit, after a failed commit)
--   reads committed receipts, chunks and staged parts before deleting a staged object;
--   sessionstore.Store.ExternalUpload (syncintake.Store receipts) reads seals and receipts;
--   sessionstore.Store.recordUpload reads the engine seal.
GRANT SELECT ON TABLE :"schema".session_external_receipts, :"schema".session_external_parts,
    :"schema".session_engine_seals TO :"role";

-- Tenant row (sessionstore.Store.lockAdmission, admit.go): creates the row and locks it
-- FOR NO KEY UPDATE. A row lock needs UPDATE on one column; last_claim is granted only for
-- that, and apid never writes it.
GRANT INSERT ON TABLE :"schema".queue_tenants TO :"role";
GRANT UPDATE (last_claim) ON TABLE :"schema".queue_tenants TO :"role";

-- Manifest (sessionstore.completeExternalManifest and registerReceipt, external_upload.go
-- and engine_seal.go): registers the receipt, stages parts, reads them back, marks the
-- receipt committed and deletes the staged parts in the same transaction.
GRANT INSERT ON TABLE :"schema".session_external_receipts TO :"role";
GRANT UPDATE (committed) ON TABLE :"schema".session_external_receipts TO :"role";
GRANT INSERT, DELETE ON TABLE :"schema".session_external_parts TO :"role";

-- Chunks (sessionstore.admitChunk, admit.go): inserts a new chunk or appends the upload to
-- an existing one. Parking (sessionstore.stampAdmission parkSQL, allowance.go) stamps the
-- inserted chunks.
GRANT INSERT ON TABLE :"schema".session_chunks TO :"role";
GRANT UPDATE (upload_ids, upload_details, ready_at, allowance_deadline, metadata)
    ON TABLE :"schema".session_chunks TO :"role";

-- Sessions (sessionstore.bindSession, admit.go): inserts the session or widens its capture
-- range and reopens one closed as empty (reopenEmptySQL). Postgres checks every column the
-- upsert names, so a missing one refuses every upload, not only a re-bind. apid never sets
-- deleted_at, so the session_privacy_deleted trigger does not fire.
GRANT INSERT ON TABLE :"schema".sessions TO :"role";
GRANT UPDATE (capture_start_s, capture_end_s, last_chunk_at, empty_at, initialize_started_at)
    ON TABLE :"schema".sessions TO :"role";

-- Free allowance (sessionstore.available and reserve, allowance.go): reads the owner's
-- reservations and records the introductory grant spent.
GRANT INSERT ON TABLE :"schema".owner_usage TO :"role";
GRANT SELECT, INSERT ON TABLE :"schema".session_audio_reservations TO :"role";
GRANT UPDATE (seconds) ON TABLE :"schema".session_audio_reservations TO :"role";

-- Handback (sessionstore.ExternalOwners.Handback -> Store.SealEpoch, engine_seal.go): seals
-- the epoch and fails the orphaned chunks of deleted sessions before handing the owner back.
GRANT SELECT (uid, conversation_id, blocked) ON TABLE :"schema".session_record_retention TO :"role";
GRANT INSERT ON TABLE :"schema".session_engine_seals TO :"role";
GRANT UPDATE (sealed_through) ON TABLE :"schema".session_engine_seals TO :"role";
GRANT UPDATE (state, lease_until, settled_at) ON TABLE :"schema".session_chunks TO :"role";
