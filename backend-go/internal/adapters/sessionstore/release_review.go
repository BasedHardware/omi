package sessionstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (s *Store) releaseHistory(ctx context.Context, a queue.Admitting) (docstore.ReleaseHistory, error) {
	var h docstore.ReleaseHistory
	if s.Plans == nil || s.Plans.Docs == nil {
		return h, session.ErrPrivacyPending
	}
	err := s.Plans.Docs.FencedRead(ctx, a, a.Tenant(), func(tx *docstore.Tx) error {
		var err error
		h, err = tx.ReleaseHistory()
		return err
	})
	return h, err
}

// Keep a review separate from the ordinary Process button. The copy retains
// its original age limit. Only a fresh comparison can return it to work.
const reviewPending = `COALESCE(c.metadata ? 'release_review',false)`

const parkReviewSQL = `UPDATE session_chunks c SET state='pending',ready_at='infinity',
 allowance_deadline=statement_timestamp()+interval '12 hours',settled_at=NULL,
 metadata=COALESCE(metadata,'{}'::jsonb)||'{"release_review":true}'::jsonb
 WHERE c.uid=$1 AND c.chunk_key=ANY($2) AND c.state IN ('pending','failed')`

// A dispatch or publication can race a notice received after payment. Lock
// the exact lease or unpublished revision and give back only the balance
// still reserved. Drop an unpublished result before making its file retryable.
// Usage receipts only grow. Remember which ones settled before dropping
// the result, including a comparison that has not yet recorded speech.
func holdReleased(ctx context.Context, tx pgx.Tx, uid, id string, token *string) error {
	_, err := tx.Exec(ctx, `WITH held AS (
 SELECT c.chunk_key,c.metadata->>'free_period' AS period,
 CASE WHEN c.metadata ? 'free_settled' THEN least((c.metadata->>'free_reserved')::float8,c.speech_seconds)
 ELSE (c.metadata->>'free_reserved')::float8 END AS balance
 FROM session_chunks c JOIN sessions s USING(uid,session_id)
 WHERE c.uid=$1 AND c.metadata ? 'paid_release' AND
 ((c.chunk_key=$2 AND (c.state='reserved' AND c.reservation=$3 OR c.state='pending' AND $3=''))
 OR ($3 IS NULL AND c.session_id=$2 AND c.state='complete' AND c.result_revision>s.flushed)) FOR UPDATE OF c
 ), parked AS (
 UPDATE session_chunks c SET state='pending',ready_at='infinity',allowance_deadline=statement_timestamp()+interval '12 hours',
 metadata=(c.metadata-ARRAY['paid_release','paid_until','free_reserved','free_period','free_settled','speech_due','vendor_job'])||'{"release_review":true}'::jsonb
 ||CASE WHEN c.state<>'complete' OR c.metadata->>'release_usage'='speech' THEN '{}'::jsonb
        WHEN c.metadata ? 'speech_due' OR c.speech_seconds=0 THEN '{"release_usage":"owner"}'::jsonb
        ELSE '{"release_usage":"speech"}'::jsonb END,
 result=NULL,result_revision=NULL,speech_seconds=0,authorized_at=NULL,reservation=NULL,reserved_at=NULL,lease_until=NULL,
 settled_at=NULL,attempts=GREATEST(0,c.attempts-1)
 FROM held h WHERE c.uid=$1 AND c.chunk_key=h.chunk_key RETURNING h.period,h.balance)
 UPDATE session_audio_reservations r SET seconds=GREATEST(0,r.seconds-b.balance)
 FROM (SELECT period,sum(balance) balance FROM parked WHERE period IS NOT NULL GROUP BY period) b
 WHERE r.uid=$1 AND r.request_key=$4||b.period`, uid, id, token, grantKey)
	return err
}

// checkRelease runs before granting compute and again just before dispatch.
func (s *Store) checkRelease(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string) (bool, error) {
	var c coveredChunk
	var lease string
	c.key = key
	err := s.pool.QueryRow(ctx, `SELECT c.capture_start_s,c.capture_end_s,COALESCE((c.metadata->>'untrusted_capture')::bool,false),
 COALESCE(c.reservation,''), COALESCE(NULLIF(c.metadata->>'source',''),'omi'),COALESCE(c.metadata->>'client_device_id',''),
 `+oneIPhone+` AND NOT c.metadata ? 'already_recorded'
 FROM session_chunks c WHERE c.uid=$1 AND c.chunk_key=$2 AND (c.state='reserved' OR c.state='pending' AND $3='')
 AND c.metadata ? 'paid_release' AND ($3='' OR c.reservation=$3)`, a.Tenant(), key, token).Scan(&c.at.start, &c.at.end, &c.untrusted, &lease, &c.by.source, &c.by.device, &c.dated)
	if errors.Is(err, pgx.ErrNoRows) {
		return true, nil
	}
	if err != nil {
		return false, err
	}
	h, err := s.releaseHistory(ctx, a)
	if err == nil && !h.MayInclude(moment(c.at.start), moment(c.at.end), c.untrusted) {
		if !c.dated || c.untrusted {
			return true, nil
		}
		// A seal can land while the release waits for the admission lock.
		// A fresh complete comparison is required before sending the audio.
		c.retry = true
		recorded, readErr := s.compareRecordings(ctx, a, []coveredChunk{c}, map[stagedCopy]bool{})
		if seconds, ok := recorded[key]; readErr == nil && ok && seconds == 0 {
			return true, nil
		}
	}
	uid := a.Tenant()
	err = pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if lockErr := s.lockAdmission(ctx, tx, uid); lockErr != nil {
			return lockErr
		}
		return holdReleased(ctx, tx, uid, string(key), &lease)
	})
	if token == "" && err == nil {
		return false, session.ErrReleaseReview
	}
	return false, err
}

func checkReleasedRows(ctx context.Context, tx pgx.Tx, row *session.Session) error {
	if row.Kind != session.ExternalUpload {
		return nil
	}
	return tx.QueryRow(ctx, `SELECT EXISTS(SELECT FROM session_chunks WHERE uid=$1 AND session_id=$2
 AND state='complete' AND metadata ? 'paid_release' AND result_revision>$3)`, row.UID, row.ID, row.Flushed).Scan(&row.Released)
}

func parkPublication(ctx context.Context, tx pgx.Tx, row session.Session) error {
	if err := holdReleased(ctx, tx, row.UID, row.ID, nil); err != nil {
		return err
	}
	if _, err := tx.Exec(ctx, `UPDATE sessions SET dirty_since=NULL,flushed=revision,
 empty_at=CASE WHEN conversation_id IS NULL AND NOT EXISTS(
 SELECT FROM session_chunks WHERE uid=$1 AND session_id=$2 AND state IN ('pending','reserved')
 AND ready_at<'infinity' AND allowance_deadline IS NULL) THEN statement_timestamp() ELSE empty_at END
 WHERE uid=$1 AND session_id=$2
 AND NOT EXISTS(SELECT FROM session_chunks WHERE uid=$1 AND session_id=$2 AND state='complete' AND result_revision>$3)`, row.UID, row.ID, row.Flushed); err != nil {
		return err
	}
	return tx.Commit(ctx)
}

func flushRefusal(ctx context.Context, tx pgx.Tx, row session.Session, err error) error {
	if errors.Is(err, session.ErrReleaseReview) {
		return parkPublication(ctx, tx, row)
	}
	if closed, ok := errors.AsType[session.ClosedError](err); ok {
		if err = closeSession(ctx, tx, row, closed); err != nil {
			return err
		}
		return tx.Commit(ctx)
	}
	if errors.Is(err, session.ErrDeleted) {
		if err = endLost(ctx, tx, row, err); err != nil {
			return err
		}
		return tx.Commit(ctx)
	}
	return err
}
