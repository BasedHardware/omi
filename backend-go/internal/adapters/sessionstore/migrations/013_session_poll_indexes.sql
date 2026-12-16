-- Migrate runs the file in one transaction. Bound each lock wait and
-- index build so a busy database can roll back and retry migrate-only.
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '120s';

-- Match PromotionTargets and SummaryTargets before probing active chunks.
CREATE INDEX session_promotion_ready ON sessions (last_chunk_at, uid, session_id)
    WHERE kind='native_record' AND finish IS NOT NULL AND finished_at IS NULL
      AND deleted_at IS NULL AND empty_at IS NULL AND conversation_id IS NOT NULL
      AND dirty_since IS NULL AND revision=flushed AND revision>0;

CREATE INDEX session_summary_ready ON sessions (COALESCE(summary_retry_at, last_chunk_at), uid, session_id)
    WHERE deleted_at IS NULL AND conversation_id IS NOT NULL AND summary_at IS NULL
      AND revision=flushed AND revision>0;

-- session_publication_targets checks eligibility and privacy in this order.
CREATE INDEX session_publication_due ON sessions (COALESCE(last_result_at, last_chunk_at), uid, session_id)
    WHERE deleted_at IS NULL AND empty_at IS NULL
      AND (conversation_id IS NULL OR dirty_since IS NOT NULL OR revision=0);
