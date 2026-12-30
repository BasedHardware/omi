-- Workerd and replay must filter the same work before taking a bounded batch.
-- Supersedes 006: parked chunks no longer count as eligible compute for Initialize.
CREATE OR REPLACE FUNCTION session_publication_targets(as_of timestamptz, batch_size integer)
RETURNS TABLE(uid text, session_id text) LANGUAGE sql STABLE AS $$
    SELECT s.uid, s.session_id
    FROM sessions s
    JOIN queue_tenants q ON q.uid = s.uid
    WHERE s.deleted_at IS NULL AND s.empty_at IS NULL
      AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid = s.uid AND p.refused)
      AND NOT EXISTS (
          SELECT FROM session_privacy_purges p WHERE p.uid = s.uid AND p.conversation_id <> ''
            AND p.conversation_id = COALESCE(s.conversation_id, s.session_id))
      AND (
          -- Initialize only when results or eligible compute exist.
          (s.conversation_id IS NULL AND (s.revision > 0 OR EXISTS (
              SELECT FROM session_chunks c WHERE c.uid = s.uid AND c.session_id = s.session_id
                AND c.state IN ('pending','reserved')
                -- A parked chunk cannot be claimed until released, so it opens no placeholder.
                AND c.ready_at < 'infinity' AND c.allowance_deadline IS NULL
                AND (c.route <> 'gpu' OR q.entitlement_check_at IS NULL OR c.metadata->>'funding' = 'byok'))))
          OR (s.dirty_since IS NOT NULL AND
              (s.last_result_at <= as_of - interval '10 seconds' OR s.dirty_since <= as_of - interval '60 seconds'))
          -- Drain retires even an initialized placeholder, and expedites finished recordings.
          OR ((s.revision = 0 OR (s.dirty_since IS NOT NULL AND s.finish IS NOT NULL))
              AND NOT EXISTS (
                  SELECT FROM session_chunks c WHERE c.uid = s.uid AND c.session_id = s.session_id
                    AND c.state IN ('pending','reserved')))
      )
    ORDER BY COALESCE(s.last_result_at, s.last_chunk_at), s.uid, s.session_id
    LIMIT batch_size
$$;
