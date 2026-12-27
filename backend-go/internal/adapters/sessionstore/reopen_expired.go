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
// because its staged copy was gone (CloseCopyGone), or because its last vendor claim ended
// before the grant (expireClaims). A claim clears the deadline, so a
// row that still has one ended before that attempt was sent. Work
// stopped before its deadline failed for another reason. A privacy refusal leaves
// the staged copy due for cleanup, or already gone, whenever it came. Journal and
// held-backfill audio has its own handback. One set aside as already recorded stays closed.
const expiredHold = `(c.state='failed' AND NOT ` + finalTry + ` AND c.settled_at>=c.allowance_deadline AND c.authorized_at IS NULL AND c.result IS NULL
	AND NOT c.paid AND NOT COALESCE(c.metadata ? 'vendor_job',false)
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
// because a new upload overwrites the row's note of them. While a cleanup holds the
// owner, or when a new upload has replaced the copy meanwhile, nothing closes. The claim
// then goes back without its attempt: this one may be the last, and a chunk that runs out
// of attempts can't be sent again. A later claim closes it, or reads the new copy.
func (s *Store) CloseCopyGone(ctx context.Context, a queue.Admitting, held Lease) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	uid, closed := a.Tenant(), false
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if err := leaveToCleanup(ctx, tx, uid); err != nil {
			return err
		}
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
	if closed || err != nil && !errors.Is(err, queue.ErrState) {
		return closed && err == nil, err
	}
	// One row by itself, so it can't close a circle with the cleanup.
	write, cancel := pg.Cleanup(ctx, 5*time.Second)
	defer cancel()
	back := s.RefuseVendor(write, a, held, err, BeforeGrant)
	if errors.Is(back, session.ErrLease) {
		back = nil // The claim had already ended.
	}
	return false, errors.Join(err, back)
}

// A paid empty Modulate reply moves a GPU chunk to Soniox without a
// vendor_resend marker. In either case only the remaining vendor may run.
// Keep its route and speech spans together, even if the new upload asks for GPU.
const remainingVendor = "(" + resent + " OR (c.route='soniox' AND " + handedOver + "))"
const reopenKeys = "(" + bindingKeys + " || ARRAY['vendor_resend'] || CASE WHEN " + remainingVendor +
	" THEN ARRAY['gpu_handover','vendor_spans','vendor_skip'] ELSE ARRAY[]::text[] END)"

// Only an expired repeat that passes the same checks as reopenExpiredSQL
// can make its empty session visible for capture-gap binding.
const eligibleRepeat = expiredHold + ` AND ` + reopenScope + ` AND NOT COALESCE($3::jsonb ?| ` + serverHeldKeys + `,false)`

const prepareEmptySQL = `UPDATE sessions SET ` + reopenEmptySQL + `
	WHERE uid=$1 AND empty_at IS NOT NULL AND session_id IN (
		SELECT c.session_id FROM session_chunks c,sessions s WHERE c.uid=$1 AND c.chunk_key=$2 AND ` +
	eligibleRepeat + `)`

// reopenExpiredSQL starts an expired chunk again as its new upload describes it:
// new audio and allowance, preserving any vendor send already made.
// received_at stays, because deletions are compared with when the audio first came.
// $7 says the stored copy is under a hold: it does not end with its age, so the new
// attempt gets its full time.
const reopenExpiredSQL = `WITH reopened AS (
	UPDATE session_chunks c SET state='pending',route=CASE WHEN ` + remainingVendor + ` THEN c.route ELSE $4 END,
		object_uri=$5,object_generation=$6,attempts=0,
		settled_at=NULL,allowance_deadline=NULL,ready_at=statement_timestamp(),
		metadata=(COALESCE($3::jsonb,'{}'::jsonb)-` + reopenKeys + `)||COALESCE((SELECT jsonb_object_agg(key,value)
			FROM jsonb_each(c.metadata) WHERE key=ANY(` + reopenKeys + `)),'{}'::jsonb)
			||CASE WHEN $7::boolean THEN '{"held_copy":true}'::jsonb ELSE '{}'::jsonb END
	FROM sessions s WHERE c.uid=$1 AND c.chunk_key=$2 AND ` + eligibleRepeat + `
	RETURNING c.uid,c.session_id
) UPDATE sessions SET last_chunk_at=clock_timestamp(),` + reopenEmptySQL + `
	FROM reopened r WHERE sessions.uid=r.uid AND sessions.session_id=r.session_id
	RETURNING sessions.deleted_at IS NOT NULL`

// reopenExpired admits the new upload of an expired chunk. The caller then decides
// its allowance with the upload's new chunks, so both are judged and charged once.
func (s *Store) reopenExpired(ctx context.Context, tx pgx.Tx, row, c session.Chunk) (session.Chunk, bool, error) {
	// The new upload replaces the note of what an earlier try reserved, so that goes back first.
	var period string
	err := tx.QueryRow(ctx, `SELECT COALESCE(metadata->>'free_period','') FROM session_chunks WHERE uid=$1 AND chunk_key=$2`, c.UID, c.Key).Scan(&period)
	if err == nil && period != "" {
		_, err = tx.Exec(ctx, settleReservedSQL, c.UID, period, grantKey+period)
	}
	if err != nil {
		return row, false, err
	}
	var deleted bool
	err = tx.QueryRow(ctx, reopenExpiredSQL, c.UID, c.Key, c.Metadata, c.Route, c.Object.URI, c.Object.Generation, c.HeldCopy).Scan(&deleted)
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
