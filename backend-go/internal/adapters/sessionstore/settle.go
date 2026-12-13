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
	var byok bool
	err := tx.QueryRow(ctx, `UPDATE session_chunks c SET state=$4,result=$5,speech_seconds=$6,paid=$7,
		metadata=CASE WHEN $8 THEN COALESCE(metadata,'{}'::jsonb) || '{"speech_detected_no_text":true}'::jsonb ELSE metadata END,
        lease_until=NULL,settled_at=clock_timestamp()
		WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND state='reserved' AND authorized_at IS NOT NULL
		  AND $6 <= capture_end_s-capture_start_s+0.0000625
		RETURNING session_id,`+byokChunk, uid, key, token, state, result.Payload, result.SpeechSeconds, result.Paid, result.SpeechDetectedNoText).Scan(&sid, &byok)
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
	// A BYOK chunk keeps its own speech_seconds and paid mark as cost evidence,
	// but owner_usage meters platform funding only.
	if !byok {
		if writeErr := meterOwner(ctx, tx, uid, result); writeErr != nil {
			return false, writeErr
		}
	}
	if result.Payload != nil && !result.Failed {
		_, err = tx.Exec(ctx, `UPDATE sessions SET revision=revision+1,
			dirty_since=COALESCE(dirty_since,clock_timestamp()),last_result_at=clock_timestamp()
			WHERE uid=$1 AND session_id=$2 AND deleted_at IS NULL`, uid, sid)
	}
	return true, err
}

// byokChunk is true for a chunk the edge admitted with BYOK funding. Funding
// is stamped into metadata from the signed owner proof, never the body.
const byokChunk = "COALESCE(c.metadata->>'funding'='byok',false)"

func meterOwner(ctx context.Context, tx pgx.Tx, uid string, result session.Result) error {
	var calls int64
	if result.Paid {
		calls = 1
	}
	_, err := tx.Exec(ctx, `INSERT INTO owner_usage(uid,speech_seconds,paid_calls) VALUES ($1,$2,$3)
		ON CONFLICT(uid) DO UPDATE SET speech_seconds=owner_usage.speech_seconds+excluded.speech_seconds,
		paid_calls=owner_usage.paid_calls+excluded.paid_calls`, uid, result.SpeechSeconds, calls)
	return err
}
