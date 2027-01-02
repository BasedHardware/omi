package sessionstore

import (
	"context"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// RecordingClaimLimit bounds one claim. A shorter page means nothing else is due.
const RecordingClaimLimit = 16

// DueRecording carries the exact checkpoint leased by this pass.
type DueRecording struct {
	UID, Span, CID, Session, State string
	Bytes, Parts, Words            int64
	Observed, Deadline             time.Time
	Reason                         string // Why an earlier pass deferred the row. Empty when it is active.
}

// RecordingDueSampleCap bounds the active-overdue count scan so a large backlog still reports the exact oldest age.
const RecordingDueSampleCap = 10000

// RecordingDueSample counts active overdue Go recordings (up to RecordingDueSampleCap) and the age of the oldest one.
type RecordingDueSample struct {
	ActiveOverdue int64
	OldestSeconds float64
}

// ActiveOverdueRecordings counts active overdue Go rows (reason=”) up to RecordingDueSampleCap and
// the elapsed seconds since deadline_at of the oldest one (0 when none is overdue). Uses recordings_due.
func (s *Store) ActiveOverdueRecordings(ctx context.Context, now time.Time) (RecordingDueSample, error) {
	var sample RecordingDueSample
	err := s.pool.QueryRow(ctx, `SELECT count(*), COALESCE(GREATEST(extract(epoch FROM $1::timestamptz-min(deadline_at)),0),0)::float8
 FROM (
  SELECT deadline_at FROM recordings
  WHERE deadline_at IS NOT NULL AND deadline_at<=$1
  AND engine='go' AND state IN ('open','sealed','words_saved') AND reason=''
  ORDER BY deadline_at,uid,span_id LIMIT $2
 ) due`, now, RecordingDueSampleCap).Scan(&sample.ActiveOverdue, &sample.OldestSeconds)
	return sample, err
}

// ClaimRecordings uses recordings_due. A lost worker merely delays the next turn.
// Deferred rows only fill what active rows leave, so they never hold one back.
func (s *Store) ClaimRecordings(ctx context.Context) ([]DueRecording, error) {
	var active, deferred []DueRecording
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		var err error
		active, err = claimRecordings(ctx, tx, "reason=''", RecordingClaimLimit)
		if err != nil || len(active) == RecordingClaimLimit {
			return err
		}
		deferred, err = claimRecordings(ctx, tx, "reason<>''", RecordingClaimLimit-len(active))
		return err
	})
	if err != nil {
		return nil, err
	}
	return slices.Concat(active, deferred), nil
}

func claimRecordings(ctx context.Context, tx pgx.Tx, priority string, limit int) ([]DueRecording, error) {
	rows, err := tx.Query(ctx, `WITH due AS (
 SELECT uid,span_id FROM recordings WHERE deadline_at IS NOT NULL AND deadline_at<=now()
 AND engine='go' AND state IN ('open','sealed','words_saved') AND `+priority+`
 ORDER BY deadline_at,uid,span_id LIMIT $1 FOR UPDATE SKIP LOCKED)
 UPDATE recordings r SET deadline_at=now()+interval '5 minutes'
 FROM due WHERE r.uid=due.uid AND r.span_id=due.span_id
 RETURNING r.uid,r.span_id,r.conversation_id,r.session_id,r.state,r.audio_bytes,r.parts_rev,r.words_rev,r.observed_at,r.deadline_at,r.reason`, limit)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (r DueRecording, err error) {
		err = row.Scan(&r.UID, &r.Span, &r.CID, &r.Session, &r.State, &r.Bytes, &r.Parts, &r.Words, &r.Observed, &r.Deadline, &r.Reason)
		return r, err
	})
}

// DeferRecording moves only the reminder of a row that cannot advance. Its state and engine
// still drive Home, retention and the owner's retry. An observation or wake since claim wins.
func (s *Store) DeferRecording(ctx context.Context, a queue.Admitting, r DueRecording, delay time.Duration, reason string) error {
	if err := a.Err(); err != nil {
		return err
	}
	_, err := s.pool.Exec(ctx, `UPDATE recordings SET deadline_at=now()+$1*interval '1 microsecond',reason=$2
 WHERE uid=$3 AND span_id=$4 AND engine='go' AND state=$5 AND observed_at=$6 AND deadline_at=$7 AND words_rev=$8 AND parts_rev=$9`,
		delay.Microseconds(), reason, a.Tenant(), r.Span, r.State, r.Observed, r.Deadline, r.Words, r.Parts)
	return err
}

// FinishRecording never overwrites an observation made since claim, including a late frame.
func (s *Store) FinishRecording(ctx context.Context, a queue.Admitting, r DueRecording, state string) error {
	if e := a.Err(); e != nil {
		return e
	}
	_, e := s.pool.Exec(ctx, `UPDATE recordings SET state=$1,reason='',
 deadline_at=CASE WHEN $1 IN ('sealed','words_saved') THEN now()+interval '5 minutes' END,
 shown_rev=CASE WHEN $1='visible' THEN words_rev ELSE shown_rev END,
 words_rev=CASE WHEN $1='words_saved' THEN greatest(words_rev,1) ELSE words_rev END
 WHERE uid=$2 AND span_id=$3 AND engine='go' AND state=$4 AND observed_at=$5 AND deadline_at=$6 AND words_rev=$7 AND parts_rev=$8`,
		state, a.Tenant(), r.Span, r.State, r.Observed, r.Deadline, r.Words, r.Parts)
	return e
}

// WakeRecording is a hint, never an acknowledgement of a newer revision.
func (s *Store) WakeRecording(ctx context.Context, a queue.Admitting, id, cid string, committed time.Time) error {
	if err := a.Err(); err != nil {
		return err
	}
	_, err := s.pool.Exec(ctx, `UPDATE recordings SET deadline_at=least(deadline_at,now()),reason=''
 WHERE uid=$1 AND span_id=$2 AND session_id=$3 AND observed_at<=$4 AND state='words_saved' AND engine='go'`, a.Tenant(), cid, id, committed)
	return err
}
