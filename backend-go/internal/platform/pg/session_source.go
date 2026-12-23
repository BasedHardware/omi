package pg

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"
)

// QuarantineSourceOriginals runs under the exclusive owner privacy lock.
// target is a static SELECT of chunk_key for the exact source or alias.
// Refuse the entire transaction if a shared key already belongs to an
// unrelated deletion or the original was partly purged by an older worker.
func QuarantineSourceOriginals(ctx context.Context, tx pgx.Tx, uid, id, target string) error {
	var legacy bool
	err := tx.QueryRow(ctx, `WITH target AS (`+target+`), affected AS (
        SELECT r.uid,r.content_id,r.epoch,r.keys,r.cancelled,r.purged_count,r.v3_original_pending FROM session_external_receipts r WHERE r.uid=$1 AND r.committed
        AND EXISTS (SELECT FROM target t WHERE t.chunk_key=ANY(r.keys))
    ), blocked AS (
        SELECT FROM session_privacy_purges WHERE uid=$1 AND conversation_id=''
        UNION ALL
        SELECT FROM affected r WHERE
            ((r.cancelled OR coalesce(r.purged_count,0)>0) AND r.v3_original_pending IS NOT TRUE)
            OR cardinality(r.keys) <> coalesce(r.purged_count,0) + (
                SELECT count(*) FROM session_chunks present WHERE present.uid=r.uid AND present.chunk_key=ANY(r.keys)
            )
            OR EXISTS (
                SELECT FROM session_chunks c LEFT JOIN sessions s USING(uid,session_id)
                JOIN session_privacy_purges p ON p.uid=c.uid AND
                    (s.conversation_id=p.conversation_id OR
                     (s.conversation_id IS NULL AND p.conversation_id IN (s.session_id,s.target_conversation_id))
                     OR (c.session_id IS NULL AND c.metadata->>'conversation_id'=p.conversation_id))
                WHERE c.uid=$1 AND c.chunk_key=ANY(r.keys) AND p.v3_source IS NOT TRUE
            )
    ), quarantine AS (
        UPDATE session_external_receipts r SET cancelled=true,v3_original_pending=true
        FROM affected a WHERE (r.uid,r.content_id,r.epoch)=(a.uid,a.content_id,a.epoch)
        AND NOT EXISTS (SELECT FROM blocked)
    ) SELECT EXISTS(SELECT FROM blocked)`, uid, id).Scan(&legacy)
	if err != nil {
		return err
	}
	if legacy {
		return errors.New("source overlaps an earlier erasure")
	}
	return nil
}
