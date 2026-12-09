package sessionstore

import (
	"context"
	"encoding/json"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Settle applies the result, dirty revision and accounting as one transaction.
func (s *Store) Settle(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, result session.Result) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	if token == "" || !(result.SpeechSeconds >= 0 && result.SpeechSeconds <= 7200) ||
		(result.SpeechSeconds > 0 && result.Payload == nil) || (result.Payload != nil && !json.Valid(result.Payload)) {
		return false, session.ErrInvalid
	}
	var changed bool
	uid := a.Tenant()
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		updated, err := settle(ctx, tx, uid, key, token, result)
		changed = updated
		return err
	})
	if changed && err == nil && !result.Failed && s.ObserveCompleted != nil {
		s.ObserveCompleted("complete", 1)
	}
	return changed && err == nil, err
}

func settle(ctx context.Context, tx pgx.Tx, uid string, key session.IdempotencyKey, token string, result session.Result) (bool, error) {
	state := session.Complete
	if result.Failed {
		state = session.Failed
	}
	var sid string
	err := tx.QueryRow(ctx, `UPDATE session_chunks SET state=$4,result=$5,speech_seconds=$6,paid=$7,
		lease_until=NULL,settled_at=clock_timestamp()
		WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND state='reserved' AND authorized_at IS NOT NULL
		  AND $6 <= capture_end_s-capture_start_s+0.0000625
		RETURNING session_id`, uid, key, token, state, result.Payload, result.SpeechSeconds, result.Paid).Scan(&sid)
	if errors.Is(err, pgx.ErrNoRows) {
		var same bool
		readErr := tx.QueryRow(ctx, `SELECT COALESCE(reservation=$3 AND settled_at IS NOT NULL,false) FROM session_chunks
			WHERE uid=$1 AND chunk_key=$2`, uid, key, token).Scan(&same)
		if errors.Is(readErr, pgx.ErrNoRows) || readErr == nil && !same {
			return false, session.ErrLease
		}
		return false, readErr
	}
	if err != nil {
		return false, err
	}
	var calls int64
	if result.Paid {
		calls = 1
	}
	if _, writeErr := tx.Exec(ctx, `INSERT INTO owner_usage(uid,speech_seconds,paid_calls) VALUES ($1,$2,$3)
		ON CONFLICT(uid) DO UPDATE SET speech_seconds=owner_usage.speech_seconds+excluded.speech_seconds,
		paid_calls=owner_usage.paid_calls+excluded.paid_calls`, uid, result.SpeechSeconds, calls); writeErr != nil {
		return false, writeErr
	}
	if result.Payload != nil && !result.Failed {
		_, err = tx.Exec(ctx, `UPDATE sessions SET revision=revision+1,
			dirty_since=COALESCE(dirty_since,clock_timestamp()),last_result_at=clock_timestamp()
			WHERE uid=$1 AND session_id=$2 AND deleted_at IS NULL`, uid, sid)
	}
	return true, err
}
