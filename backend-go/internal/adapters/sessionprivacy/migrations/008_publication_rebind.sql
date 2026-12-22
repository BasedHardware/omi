-- Supersedes 007. Until SQL acknowledges the first live move, either
-- conversation may be deleted. Keep the same signature and reader grants.
CREATE OR REPLACE FUNCTION session_publication_targets(as_of timestamptz, batch_size integer)
RETURNS TABLE(uid text, session_id text) LANGUAGE sql STABLE AS $$
    SELECT s.uid, s.session_id
    FROM sessions s
    JOIN queue_tenants q ON q.uid = s.uid
    WHERE s.deleted_at IS NULL AND s.empty_at IS NULL
      AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid = s.uid AND p.refused)
      AND NOT EXISTS (
          SELECT FROM session_privacy_purges p WHERE p.uid = s.uid AND p.conversation_id <> ''
            AND (p.conversation_id=s.conversation_id
              OR (s.conversation_id IS NULL AND p.conversation_id=s.target_conversation_id)
              OR (p.conversation_id=s.session_id AND (s.conversation_id IS NULL
                  OR (s.kind='external_upload' AND s.live AND s.flushed=0 AND s.first_flush_started_at IS NOT NULL)))))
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

-- Fencing a standalone purge tombstones a row still naming the original.
-- That tombstone is not evidence that the original was deleted too.
CREATE OR REPLACE FUNCTION queue_session_privacy_purge() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM session_privacy_purges WHERE uid=NEW.uid AND finished_at IS NULL
          AND (conversation_id='' OR (conversation_id=NEW.session_id AND NEW.kind='external_upload'
              AND NEW.live AND NEW.flushed=0 AND NEW.first_flush_started_at IS NOT NULL))) THEN
        INSERT INTO session_privacy_purges(uid, conversation_id, inferred)
        VALUES (NEW.uid, NEW.conversation_id, true) ON CONFLICT DO NOTHING;
    END IF;
    RETURN NEW;
END;
$$;
