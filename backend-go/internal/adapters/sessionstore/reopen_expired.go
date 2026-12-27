package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// expiredHold is a chunk that failed only because its allowance hold ran out, or
// because its staged copy was gone (CloseCopyGone). A claim clears the deadline, so a
// row that still has one ended before that attempt was sent. Work
// stopped before its deadline failed for another reason. A privacy refusal leaves
// the staged copy due for cleanup, or already gone, whenever it came. Journal and
// held-backfill audio has its own handback. One set aside as already recorded stays closed.
const expiredHold = `(c.state='failed' AND NOT ` + finalTry + ` AND c.settled_at>=c.allowance_deadline AND c.authorized_at IS NULL AND c.result IS NULL
	AND c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL AND c.staging_purge_if_refused_at IS NULL
	AND NOT COALESCE(c.metadata ?| ` + serverHeldKeys + `,false) AND NOT ` + alreadyRecorded + `)`

const serverHeldKeys = "ARRAY['journal_generation','journal_content','hold_content']"

// replaceCopySQL picks an expired hold whose copy is old. A newer copy belongs to
// an upload that may still be on its way to admission, and an older worker may
// still take a GPU failure's copy, so both stay.
const replaceCopySQL = `SELECT COALESCE(` + expiredHold + ` AND to_timestamp(c.object_generation/1000000.0)<statement_timestamp()-interval '1 day',false)
	FROM session_chunks c WHERE c.uid=$1 AND c.chunk_key=$2`

// Replaced records an expired chunk's new copy before its upload is admitted. The
// row then names the audio in the bucket even if that admission fails, so a
// deletion or a lost privacy notice still finds it. A release may have reopened the
// chunk meanwhile: it too must read the new copy, because the old one is gone. It
// runs even if the phone has hung up, because the bucket has already changed.
func (s *Store) Replaced(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, old, now session.ObjectRef) error {
	if err := a.Err(); err != nil {
		return err
	}
	ctx, cancel := pg.Cleanup(ctx, 5*time.Second)
	defer cancel()
	_, err := s.pool.Exec(ctx, `UPDATE session_chunks c SET object_uri=$4,object_generation=$5
		WHERE c.uid=$1 AND c.chunk_key=$2 AND c.object_generation=$3`, a.Tenant(), key, old.Generation, now.URI, now.Generation)
	return err
}

// CloseCopyGone ends a claimed chunk whose staged copy the bucket no longer has. No
// retry can read it, and the phone may still have the audio, so the chunk ends like an
// expired hold: the phone may send it again. Its reserved minutes go back at once,
// because a new upload overwrites the row's note of them. If a new upload has replaced
// the copy meanwhile, the lease runs out and the next claim reads that one.
func (s *Store) CloseCopyGone(ctx context.Context, a queue.Admitting, held Lease) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	uid, closed := a.Tenant(), false
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if err := s.lockAdmission(ctx, tx, uid); err != nil {
			return err
		}
		var period string
		err := tx.QueryRow(ctx, `UPDATE session_chunks c SET state='failed',lease_until=NULL,
			settled_at=statement_timestamp(),allowance_deadline=statement_timestamp()
			WHERE c.uid=$1 AND c.chunk_key=$2 AND c.reservation=$3 AND c.state='reserved'
			  AND c.authorized_at IS NULL AND c.object_generation=$4
			RETURNING COALESCE(c.metadata->>'free_period','')`,
			uid, held.Chunk.Key, held.Reservation(), held.Chunk.Object.Generation).Scan(&period)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil
		}
		closed = err == nil
		if err != nil || period == "" {
			return err
		}
		_, err = tx.Exec(ctx, settleReservedSQL, uid, period, grantKey+period)
		return err
	})
	return closed && err == nil, err
}

// reopenExpiredSQL starts an expired chunk again as its new upload describes it:
// that upload's audio, route and metadata, and no trace of the earlier hold.
// received_at stays, because deletions are compared with when the audio first came.
// $7 says the stored copy is under a hold: it does not end with its age, so the new
// attempt gets its full time. A chunk that a deleted upload stopped starts again the same way
// for another upload ($8), never for that one, and remembers which one was deleted.
const reopenExpiredSQL = `WITH reopened AS (
	UPDATE session_chunks c SET state='pending',route=$3,object_uri=$4,object_generation=$5,attempts=0,
		settled_at=NULL,allowance_deadline=NULL,ready_at=statement_timestamp(),
		reservation=NULL,reserved_at=NULL,authorized_at=NULL,speech_seconds=0,
		staging_purge_at=NULL,staging_wait_reason=NULL,staging_wait_since=NULL,
		metadata=(COALESCE($6::jsonb,'{}'::jsonb)-` + bindingKeys + `)||COALESCE((SELECT jsonb_object_agg(key,value)
			FROM jsonb_each(c.metadata) WHERE key=ANY(` + bindingKeys + `)),'{}'::jsonb)
			||CASE WHEN $7::boolean THEN '{"held_copy":true}'::jsonb ELSE '{}'::jsonb END
			||CASE WHEN ` + ownerStopped + ` OR COALESCE(c.metadata ? 'owner_cancelled_before',false) THEN jsonb_build_object('owner_cancelled_before',
				COALESCE(c.metadata->'owner_cancelled_before','[]'::jsonb)||COALESCE(c.metadata->'owner_cancelled','[]'::jsonb)) ELSE '{}'::jsonb END
	FROM sessions s WHERE c.uid=$1 AND c.chunk_key=$2 AND ` + reopenScope + `
		AND (` + expiredHold + ` OR ` + reopenableStop + `)
		AND NOT COALESCE(c.metadata->'owner_cancelled' ? $8 OR c.metadata->'owner_cancelled_before' ? $8,false)
		AND NOT COALESCE($6::jsonb ?| ` + serverHeldKeys + `,false)
	RETURNING c.uid,c.session_id
) UPDATE sessions SET last_chunk_at=clock_timestamp(),` + reopenEmptySQL + `
	FROM reopened r WHERE sessions.uid=r.uid AND sessions.session_id=r.session_id
	RETURNING sessions.deleted_at IS NOT NULL`

// reopenExpired admits the new upload of an expired chunk, or of one stopped for another upload. The caller then decides
// its allowance with the upload's new chunks, so both are judged and charged once.
func (s *Store) reopenExpired(ctx context.Context, tx pgx.Tx, handle string, row, c session.Chunk) (session.Chunk, bool, error) {
	if err := refuseStopped(ctx, tx, handle, row); err != nil || !s.SecondTranscriber || row.State != session.Failed || c.State != session.Pending {
		return row, false, err
	}
	var deleted bool
	err := tx.QueryRow(ctx, reopenExpiredSQL, c.UID, c.Key, c.Route, c.Object.URI, c.Object.Generation, c.Metadata, c.HeldCopy, handle).Scan(&deleted)
	if errors.Is(err, pgx.ErrNoRows) {
		return row, false, nil
	}
	if err == nil && deleted {
		err = session.ErrDeleted
	}
	if err != nil {
		return row, false, err
	}
	s.observeHandoverTo("hold_expired")
	row, err = lookup(ctx, tx, c.UID, c.Key)
	return row, err == nil, err
}
