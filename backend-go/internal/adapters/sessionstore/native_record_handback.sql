-- Operator handback for a pending native_record_handbacks entry on a Record job.
-- Find jobs with native_record_handback_pending=true. After recovery, remove
-- the matching handle transactionally and clear the flag only when empty.
-- Bind the job owner ($1) and the entry's original upload handle ($2). Run
-- under the current owner privacy fence. Never retry the whole upload or
-- reset paid attempts. Recheck deletion, pin and funding before recovery.
-- Deduplicate across reseals by (uid, chunk_key). A deleted session counts
-- as failed in Status but must never be handed back.
SELECT c.chunk_key
FROM session_chunks c
JOIN sessions s ON s.uid = c.uid AND s.session_id = c.session_id
JOIN queue_tenants t ON t.uid = c.uid
WHERE c.uid = $1 AND c.upload_ids @> ARRAY[$2::text]
  AND c.kind = 'native_record' AND c.state = 'failed'
  AND s.deleted_at IS NULL
ORDER BY c.chunk_key
