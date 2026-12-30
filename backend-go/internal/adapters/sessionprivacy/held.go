package sessionprivacy

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// HeldCursor advances even past rows waiting for publication or a legal hold.
type HeldCursor struct{ owner, key string }

// Keep retry sources for sessionstore's expiredHold, interrupted vendor
// sends and scheduled second errors. FailGPU leaves settled_at unset.
// A positive already_recorded closes a hold, while zero allows a retry.
const heldFailed = `c.state='failed' AND c.settled_at IS NOT NULL
 AND NOT COALESCE(c.metadata ? 'second_error_due',false)
 AND NOT (c.authorized_at IS NULL AND c.allowance_deadline IS NOT NULL
 AND c.settled_at>=c.allowance_deadline AND c.result IS NULL
 AND c.staging_purge_if_refused_at IS NULL
 AND NOT COALESCE(c.metadata ?| ARRAY['journal_generation','journal_content','hold_content'],false)
 AND NOT COALESCE(c.metadata->>'vendor_resend'='second_error',false)
 AND NOT COALESCE((c.metadata->>'already_recorded')::float8>0,false))
 AND NOT (c.authorized_at IS NOT NULL AND c.result IS NULL AND c.result_revision IS NULL
 AND c.route IS NOT NULL AND NOT COALESCE(c.metadata ?| ARRAY['failure_reason','vendor_job','vendor_resend'],false)
 AND NOT (c.route='soniox' AND COALESCE(c.metadata ? 'gpu_handover',false)))`

// Saved audio needs publication of this chunk's transcript revision.
// No words and terminal failures have nothing to publish. An abandoned
// intent owes only the extra copy, never the original staging source.
const heldDue = `c.staging_purge_at IS NULL AND (
 (c.object_uri LIKE '%/session-held/owners/%' AND ((` + heldFailed + `)
 OR (c.state='complete' AND (c.audio_state='no_words' OR (c.audio_state='saved'
 AND c.result IS NOT NULL AND c.result_revision>0
 AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false)
 AND EXISTS (SELECT FROM sessions s WHERE s.uid=c.uid AND s.session_id=c.session_id
 AND s.conversation_id IS NOT NULL AND s.deleted_at IS NULL AND s.flushed>=c.result_revision))))))
 OR (c.metadata ? 'coldline_intent' AND (c.metadata->>'coldline_intent')::timestamptz<now()-interval '1 minute'
 AND c.object_uri NOT LIKE '%/session-held/owners/%'))`

// PurgeHeld uses a bounded primary-key page, even when there is no work.
// It remains independent of the writer switch. Deletion and account erasure
// still take their normal paths regardless of the released-audio pause.
func (s Store) PurgeHeld(ctx context.Context, after *HeldCursor, e Eraser, remove func(context.Context, string, string, func() bool) (bool, error)) error {
	var next HeldCursor
	var due bool
	scanErr := s.pool.QueryRow(ctx, `WITH page AS MATERIALIZED (
 SELECT uid,chunk_key,COALESCE((`+heldDue+`),false) AS due
 FROM session_chunks c WHERE (uid,chunk_key)>($1,$2) ORDER BY uid,chunk_key LIMIT 4096
 ), candidate AS (SELECT uid,chunk_key,due FROM page WHERE due ORDER BY uid,chunk_key LIMIT 1)
 SELECT uid,chunk_key,due FROM (SELECT uid,chunk_key,due FROM candidate UNION ALL
 (SELECT uid,chunk_key,due FROM page ORDER BY uid DESC,chunk_key DESC LIMIT 1)) choices
 ORDER BY due DESC,uid,chunk_key LIMIT 1`, after.owner, after.key).Scan(&next.owner, &next.key, &due)
	if errors.Is(scanErr, pgx.ErrNoRows) {
		*after = HeldCursor{}
		return nil
	}
	if scanErr != nil {
		return scanErr
	}
	*after = next
	if !due {
		return nil
	}
	ctx, work := e.slice(ctx)
	txErr := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		locked, err := tryOwner(ctx, tx, next.owner)
		if err != nil || !locked {
			return err
		}
		var pinned bool
		err = tx.QueryRow(ctx, `SELECT object_uri LIKE '%/session-held/owners/%' FROM session_chunks c
 WHERE uid=$1 AND chunk_key=$2 AND `+heldDue+` FOR UPDATE SKIP LOCKED`, next.owner, next.key).Scan(&pinned)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		if err = work.permit(ctx, next.owner); err != nil {
			return err
		}
		gone, err := remove(ctx, next.owner, next.key, func() bool { return SliceSpent(ctx) })
		if err != nil {
			return errors.Join(ErrStorage, err)
		}
		if !gone {
			return ErrMore
		}
		_, err = tx.Exec(ctx, `UPDATE session_chunks SET metadata=metadata-'coldline_intent',
 object_uri=CASE WHEN NOT $3 THEN object_uri END,object_generation=CASE WHEN NOT $3 THEN object_generation END
 WHERE uid=$1 AND chunk_key=$2`, next.owner, next.key, pinned)
		return err
	})
	work.end(ctx, txErr)
	if errors.Is(txErr, errHeld) || errors.Is(txErr, ErrMore) {
		return nil
	}
	return txErr
}
