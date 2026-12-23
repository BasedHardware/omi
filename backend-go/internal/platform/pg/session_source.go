package pg

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"
)

// QuarantineSourceOriginals runs under the exclusive owner privacy lock.
// target is a static SELECT of chunk_key for the exact source or alias.
// Refuse the entire transaction on any mixed original or prior deletion.
func QuarantineSourceOriginals(ctx context.Context, tx pgx.Tx, uid, id, target string) error {
	var legacy bool
	err := tx.QueryRow(ctx, `WITH target AS (`+target+`), affected AS (
        SELECT r.uid,r.content_id,r.epoch,r.keys,r.cancelled,r.purged_count,r.v3_original_pending
        FROM session_external_receipts r WHERE r.uid=$1 AND r.committed
        AND EXISTS (SELECT FROM target t WHERE t.chunk_key=ANY(r.keys))
    ), legacy AS (
        SELECT conversation_id AS id FROM session_privacy_purges
        WHERE uid=$1 AND v3_source IS NOT TRUE
    ), blocked AS (
        SELECT FROM legacy WHERE id=''
        UNION ALL
        -- A provisional session can have two purge identities and no receipt or chunks.
        SELECT FROM sessions s JOIN legacy p ON p.id IN (s.conversation_id,s.session_id,s.target_conversation_id)
        WHERE s.uid=$1 AND (s.conversation_id=$2 OR
              (s.conversation_id IS NULL AND $2 IN (s.session_id,s.target_conversation_id)))
        UNION ALL
        SELECT FROM target t JOIN session_chunks c ON c.uid=$1 AND c.chunk_key=t.chunk_key
        JOIN legacy p ON p.id IN (c.session_id,c.metadata->>'conversation_id','chunk/'||t.chunk_key,'bss_'||t.chunk_key)
        UNION ALL
        -- An absent SQL purge for a neighbour does not prove the neighbour is live.
        -- Do not change the receipt or any session until all keys belong to this target.
        SELECT FROM affected r WHERE r.cancelled OR coalesce(r.purged_count,0)>0 OR r.v3_original_pending
            OR cardinality(r.keys) <> (SELECT count(*) FROM target t WHERE t.chunk_key=ANY(r.keys))
    ), quarantine AS (
        UPDATE session_external_receipts r SET cancelled=true,v3_original_pending=true
        FROM affected a WHERE (r.uid,r.content_id,r.epoch)=(a.uid,a.content_id,a.epoch)
        AND NOT EXISTS (SELECT FROM blocked)
    ) SELECT EXISTS(SELECT FROM blocked)`, uid, id).Scan(&legacy)
	if err != nil {
		return err
	}
	if legacy {
		return errors.New("source has a mixed receipt or earlier erasure")
	}
	return nil
}
