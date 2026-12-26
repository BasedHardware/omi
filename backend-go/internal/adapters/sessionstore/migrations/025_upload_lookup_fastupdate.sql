-- Upload polls would otherwise scan the GIN pending list on every lookup.
SET LOCAL lock_timeout = '2s';
ALTER INDEX session_upload_lookup SET (fastupdate = off);
