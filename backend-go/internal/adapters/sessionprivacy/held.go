package sessionprivacy

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// HeldCursor advances even past rows waiting for publication or a legal hold.
type HeldCursor struct{ owner, key string }

// A committed pointer needs both durable playback and publication of this
// chunk's own transcript revision. An abandoned intent has no such pointer:
// only its extra copy is disposable, never the original staging source.
const heldDue = `c.staging_purge_at IS NULL AND (
 (c.object_uri LIKE '%/session-held/owners/%' AND c.state='complete'
 AND c.result IS NOT NULL AND c.result_revision>0 AND c.audio_state='saved'
 AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false)
 AND EXISTS (SELECT FROM sessions s WHERE s.uid=c.uid AND s.session_id=c.session_id
 AND s.conversation_id IS NOT NULL AND s.deleted_at IS NULL AND s.flushed>=c.result_revision))
 OR (c.metadata ? 'coldline_intent' AND (c.metadata->>'coldline_intent')::timestamptz<now()-interval '1 minute'
 AND c.object_uri NOT LIKE '%/session-held/owners/%'))`

// PurgeHeld uses a bounded primary-key page, even when there is no work.
// It remains independent of the writer switch. Deletion and account erasure
// still take their normal paths regardless of the released-audio pause.
func (s Store) PurgeHeld(ctx context.Context, after *HeldCursor, e Eraser, paused bool, remove func(context.Context, string, string, func() bool) (bool, error)) error {
	if paused {
		return nil
	}
	var next HeldCursor
	var due bool
	err := s.pool.QueryRow(ctx, `WITH page AS MATERIALIZED (
 SELECT uid,chunk_key,COALESCE((`+heldDue+`),false) AS due
 FROM session_chunks c WHERE (uid,chunk_key)>($1,$2) ORDER BY uid,chunk_key LIMIT 4096
 ), candidate AS (SELECT * FROM page WHERE due ORDER BY uid,chunk_key LIMIT 1)
 SELECT * FROM (SELECT * FROM candidate UNION ALL
 (SELECT * FROM page ORDER BY uid DESC,chunk_key DESC LIMIT 1)) choices
 ORDER BY due DESC,uid,chunk_key LIMIT 1`, after.owner, after.key).Scan(&next.owner, &next.key, &due)
	if errors.Is(err, pgx.ErrNoRows) {
		*after = HeldCursor{}
		return nil
	}
	if err != nil {
		return err
	}
	*after = next
	if !due {
		return nil
	}
	ctx, work := e.slice(ctx)
	err = pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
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
	work.end(ctx, err)
	if errors.Is(err, errHeld) || errors.Is(err, ErrMore) {
		return nil
	}
	return err
}
