package sessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
const expiredHold = `(c.state='failed' AND c.settled_at>=c.allowance_deadline AND c.authorized_at IS NULL AND c.result IS NULL
	AND c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL AND c.staging_purge_if_refused_at IS NULL
	AND NOT COALESCE(c.metadata ?| ` + serverHeldKeys + `,false) AND NOT ` + alreadyRecorded + `)`

// erasedWaiting is a chunk that had never been sent when its owner turned cloud sync off, so the
// server erased its audio without a transcript. Only that cleanup, or the one of an account on E2EE,
// clears object_uri. New uploads are refused until the owner allows them again. A chunk on its way to
// another transcriber starts its attempts over, so only its marks tell that it was sent. A GPU that gave
// its grant back transcribed nothing, so that audio may start again.
const erasedWaiting = `(c.state='failed' AND c.settled_at IS NOT NULL AND c.authorized_at IS NULL AND NOT c.paid AND c.attempts=0
	AND c.result IS NULL AND c.object_uri IS NULL AND c.staging_purge_at IS NULL AND c.staging_purge_if_refused_at IS NULL
	AND NOT COALESCE(c.metadata ?| ` + sentMarks + `,false)
	AND NOT COALESCE(c.metadata ?| ` + serverHeldKeys + `,false) AND NOT ` + alreadyRecorded + `)`

// sentMarks say that a chunk was sent to a transcriber, or that a send may have reached one.
const sentMarks = "ARRAY['gpu_handover','vendor_resend','vendor_job','vendor_sent']"

// startsAgain is a chunk that a new upload of the same audio starts again as new.
const startsAgain = `(` + expiredHold + ` OR ` + erasedWaiting + `)`

const serverHeldKeys = "ARRAY['journal_generation','journal_content','hold_content']"

// replaceCopySQL picks an expired hold whose copy is old. A newer copy belongs to
// an upload that may still be on its way to admission, and an older worker may
// still take a GPU failure's copy, so both stay.
const replaceCopySQL = `SELECT COALESCE(` + expiredHold + ` AND to_timestamp(c.object_generation/1000000.0)<statement_timestamp()-interval '1 day',false)
	FROM session_chunks c WHERE c.uid=$1 AND c.chunk_key=$2`

// endedBindingSQL lists every conversation an ended chunk belonged to. A session closed as empty forgets
// its own, and then only its chunks still name the recording they were matched to.
const endedBindingSQL = `SELECT n.ids,c.capture_start_s,c.capture_end_s,COALESCE(c.metadata->'untrusted_capture'='true'::jsonb,false),
	EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid=c.uid AND p.conversation_id=ANY(n.ids))
	FROM session_chunks c JOIN sessions s USING(uid,session_id) CROSS JOIN LATERAL (
		SELECT array_agg(DISTINCT id) AS ids FROM (
			SELECT unnest(ARRAY[s.session_id,s.conversation_id,s.target_conversation_id]) AS id
			UNION ALL SELECT unnest(ARRAY[d.metadata->>'conversation_id',d.metadata->>'device_target'])
				FROM session_chunks d WHERE d.uid=c.uid AND d.session_id=c.session_id) names WHERE id<>'') n
	WHERE c.uid=$1 AND c.chunk_key=$2 AND ` + startsAgain

// checkEnded refuses audio whose conversation was deleted after the chunk ended. The deletion always marks
// the card, but these tables only while the audio was there to erase. Audio that was partly cut stays closed too.
func (s *Store) checkEnded(ctx context.Context, a queue.Admitting, key session.IdempotencyKey) error {
	ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	var binding docstore.DeletionBinding
	var fenced bool
	err := s.pool.QueryRow(ctx, endedBindingSQL, a.Tenant(), key).Scan(&binding.IDs, &binding.Start, &binding.End, &binding.Untrusted, &fenced)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil // a GPU failure, which keeps its marks
	}
	if err != nil {
		return err
	}
	if fenced {
		return session.ErrDeleted
	}
	if s.ReadDeletion == nil {
		return session.ErrPrivacyPending
	}
	gone, err := s.ReadDeletion(ctx, a, []docstore.DeletionBinding{binding})
	if gone || UnsettledDeletion(err) {
		return session.ErrDeleted
	}
	return err
}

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

// reopenExpiredSQL starts such a chunk again as its new upload describes it:
// that upload's audio, route and metadata, and no trace of the earlier hold. That it had
// been sent stays known, for a later erase.
// received_at stays, because deletions are compared with when the audio first came.
// $7 says the stored copy is under a hold: it does not end with its age, so the new
// attempt gets its full time.
// An erased chunk needs a copy made since. A page stored before the erase still names the old one.
const reopenExpiredSQL = `WITH reopened AS (
	UPDATE session_chunks c SET state='pending',route=$3,object_uri=$4,object_generation=$5,attempts=0,
		settled_at=NULL,allowance_deadline=NULL,ready_at=statement_timestamp(),
		metadata=(COALESCE($6::jsonb,'{}'::jsonb)-` + bindingKeys + `)||COALESCE((SELECT jsonb_object_agg(key,value)
			FROM jsonb_each(c.metadata) WHERE key=ANY(` + bindingKeys + `)),'{}'::jsonb)
			||CASE WHEN $7::boolean THEN '{"held_copy":true}'::jsonb ELSE '{}'::jsonb END
			||CASE WHEN c.metadata ?| ` + sentMarks + ` THEN '{"vendor_sent":true}'::jsonb ELSE '{}'::jsonb END
	FROM sessions s WHERE c.uid=$1 AND c.chunk_key=$2 AND ` + startsAgain + ` AND ` + reopenScope + `
		AND NOT COALESCE($6::jsonb ?| ` + serverHeldKeys + `,false)
		AND (c.object_uri IS NOT NULL OR to_timestamp($5::bigint/1000000.0)>c.settled_at)
	RETURNING c.uid,c.session_id
) UPDATE sessions SET last_chunk_at=clock_timestamp(),` + reopenEmptySQL + `
	FROM reopened r WHERE sessions.uid=r.uid AND sessions.session_id=r.session_id
	RETURNING sessions.deleted_at IS NOT NULL`

// returnReserved gives back the minutes a chunk had reserved before it started again. One erased while
// it waited to run has them, unless an admission since has returned them. A held one has none.
func returnReserved(ctx context.Context, tx pgx.Tx, old session.Chunk) error {
	var reserved struct {
		Period  string  `json:"free_period"`
		Seconds float64 `json:"free_reserved"`
		Settled bool    `json:"free_settled"`
	}
	if len(old.Metadata) > 0 {
		if err := json.Unmarshal(old.Metadata, &reserved); err != nil {
			return err
		}
	}
	if reserved.Seconds <= 0 || reserved.Settled {
		return nil
	}
	_, err := tx.Exec(ctx, "UPDATE session_audio_reservations SET seconds=GREATEST(0,seconds-$3) WHERE uid=$1 AND request_key=$2",
		old.UID, grantKey+reserved.Period, reserved.Seconds)
	return err
}

// reopenExpired admits the new upload of an expired or erased chunk. The caller then decides
// its allowance with the upload's new chunks, so both are judged and charged once.
func (s *Store) reopenExpired(ctx context.Context, tx pgx.Tx, row, c session.Chunk) (session.Chunk, bool, error) {
	if !s.SecondTranscriber || row.State != session.Failed || c.State != session.Pending {
		return row, false, nil
	}
	var deleted bool
	err := tx.QueryRow(ctx, reopenExpiredSQL, c.UID, c.Key, c.Route, c.Object.URI, c.Object.Generation, c.Metadata, c.HeldCopy).Scan(&deleted)
	if errors.Is(err, pgx.ErrNoRows) {
		return row, false, nil
	}
	if err == nil && deleted {
		err = session.ErrDeleted
	}
	if err == nil {
		err = returnReserved(ctx, tx, row)
	}
	if err != nil {
		return row, false, err
	}
	if row.Object.URI == "" {
		s.observeHandoverTo("erased_waiting")
	} else {
		s.observeHandoverTo("hold_expired")
	}
	row, err = lookup(ctx, tx, c.UID, c.Key)
	return row, err == nil, err
}
