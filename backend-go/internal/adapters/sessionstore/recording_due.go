package sessionstore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// DueRecording carries the exact checkpoint leased by this pass.
type DueRecording struct {
	UID, Span, CID, Session, State string
	Bytes, Words                   int64
	Observed, Deadline             time.Time
}

// ClaimRecordings uses recordings_due. A lost worker merely delays the next turn.
func (s *Store) ClaimRecordings(ctx context.Context) ([]DueRecording, error) {
	rows, e := s.pool.Query(ctx, `WITH due AS (
 SELECT uid,span_id FROM recordings WHERE deadline_at IS NOT NULL AND deadline_at<=now()
 AND engine='go' AND state IN ('open','sealed','words_saved')
 ORDER BY deadline_at,uid,span_id LIMIT 16 FOR UPDATE SKIP LOCKED)
 UPDATE recordings r SET deadline_at=now()+interval '5 minutes'
 FROM due WHERE r.uid=due.uid AND r.span_id=due.span_id
 RETURNING r.uid,r.span_id,r.conversation_id,r.session_id,r.state,r.audio_bytes,r.words_rev,r.observed_at,r.deadline_at`)
	if e != nil {
		return nil, e
	}
	defer rows.Close()
	var result []DueRecording
	for rows.Next() {
		var r DueRecording
		if e = rows.Scan(&r.UID, &r.Span, &r.CID, &r.Session, &r.State, &r.Bytes, &r.Words, &r.Observed, &r.Deadline); e != nil {
			return nil, e
		}
		result = append(result, r)
	}
	return result, rows.Err()
}

// FinishRecording never overwrites an observation made since claim, including a late frame.
func (s *Store) FinishRecording(ctx context.Context, a queue.Admitting, r DueRecording, state string) error {
	if e := a.Err(); e != nil {
		return e
	}
	_, e := s.pool.Exec(ctx, `UPDATE recordings SET state=$1,
 deadline_at=CASE WHEN $1 IN ('sealed','words_saved') THEN now()+interval '5 minutes' END,
 shown_rev=CASE WHEN $1='visible' THEN words_rev ELSE shown_rev END,
 words_rev=CASE WHEN $1='words_saved' THEN greatest(words_rev,1) ELSE words_rev END
 WHERE uid=$2 AND span_id=$3 AND engine='go' AND state=$4 AND observed_at=$5 AND deadline_at=$6 AND words_rev=$7`,
		state, a.Tenant(), r.Span, r.State, r.Observed, r.Deadline, r.Words)
	return e
}

// WakeRecording is a hint, never an acknowledgement of a newer revision.
func (s *Store) WakeRecording(ctx context.Context, a queue.Admitting, id, cid string, committed time.Time) error {
	if err := a.Err(); err != nil {
		return err
	}
	_, err := s.pool.Exec(ctx, `UPDATE recordings SET deadline_at=least(deadline_at,now())
 WHERE uid=$1 AND span_id=$2 AND session_id=$3 AND observed_at<=$4 AND state='words_saved' AND engine='go'`, a.Tenant(), cid, id, committed)
	return err
}
