package sessionstore

import (
	"context"
	"errors"
	"maps"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// errReadTaken means another caller has this owner's one lookup of the minute. Nothing was
// read, so nothing may be decided: the caller that did read may be about to prove a repeat.
var errReadTaken = errors.New("recordings already read this minute")

// Like the claim clock, this receipt is excluded from reservation sums, even
// on old pods. Commit before Firestore, so failures also spend the minute.
func (s *Store) takeRecordingRead(ctx context.Context, uid string) error {
	tag, err := s.pool.Exec(ctx, `INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds)
 VALUES($1,'claimat:recordings','','none',extract(epoch FROM statement_timestamp()))
 ON CONFLICT(uid,request_key) DO UPDATE SET seconds=excluded.seconds
 WHERE session_audio_reservations.seconds<=excluded.seconds-60`, uid)
	if err == nil && tag.RowsAffected() == 0 {
		return errReadTaken
	}
	return err
}

type dueFile struct {
	coveredChunk
	settled                 time.Time
	period                  string
	pastGrace, expiredProof bool
}

const dueSQL = `SELECT c.chunk_key,c.capture_start_s,c.capture_end_s,
 COALESCE(NULLIF(c.metadata->>'source',''),'omi'),c.metadata->>'client_device_id',
 c.settled_at,c.metadata->>'free_period',c.settled_at<=statement_timestamp()-interval '2 hours',
 c.settled_at<=statement_timestamp()-interval '24 hours'
 FROM session_chunks c WHERE c.uid=$1 AND c.state='complete' AND c.metadata ? 'speech_due'` + oldestFirst

// resolveSpeech is best effort. Leave time for the receipt read even if the
// conversation query times out, and keep the owner erasure fence across both stores.
func (s *Store) resolveSpeech(ctx context.Context, uid string, limit time.Duration, look *recordingLook) error {
	ctx, cancel := context.WithTimeout(ctx, limit)
	defer cancel()
	return s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		rows, err := s.pool.Query(ctx, dueSQL, uid)
		if err != nil {
			return err
		}
		due, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (d dueFile, err error) {
			d.dated, d.due = true, true
			return d, row.Scan(&d.key, &d.at.start, &d.at.end, &d.by.source, &d.by.device, &d.settled, &d.period, &d.pastGrace, &d.expiredProof)
		})
		if err != nil || len(due) == 0 {
			return err
		}
		recorded, err := s.compareDue(ctx, sc.Admitting(), due, limit-time.Second, look)
		if errors.Is(err, errReadTaken) {
			return nil
		}
		// After any other failure the 24-hour fallback still counts.
		return s.applyDue(ctx, uid, due, recorded)
	})
}

func (d dueFile) outcome(repeat float64, checked bool) string {
	switch {
	case repeat > 0:
		return "repeat"
	case checked && d.pastGrace:
		return "counted"
	case d.expiredProof:
		return "counted_unproven_old"
	default:
		return "waiting"
	}
}

func (s *Store) applyDue(ctx context.Context, uid string, due []dueFile, recorded map[session.IdempotencyKey]float64) error {
	freed := map[string]bool{}
	for _, d := range due {
		repeat, checked := recorded[d.key]
		delete(recorded, d.key)
		outcome := d.outcome(repeat, checked)
		var seconds float64
		if outcome != "waiting" {
			var err error
			seconds, err = s.decideSpeech(ctx, uid, d, repeat)
			if errors.Is(err, pgx.ErrNoRows) {
				continue
			}
			if err != nil {
				return err
			}
			if repeat > 0 {
				freed[d.period] = true
			}
		}
		if s.observeRepeat != nil {
			s.observeRepeat(outcome, seconds)
		}
	}
	if len(recorded) == 0 {
		return nil
	}
	for period := range freed {
		if err := s.releaseCompared(ctx, uid, period, recorded); err != nil {
			return err
		}
	}
	return nil

}

// Reserve part of the publication budget for the 24-hour fallback on read failure.
func (s *Store) compareDue(ctx context.Context, a queue.Admitting, due []dueFile, limit time.Duration, look *recordingLook) (map[session.IdempotencyKey]float64, error) {
	if s.Plans == nil || s.Plans.Docs == nil {
		return map[session.IdempotencyKey]float64{}, nil
	}
	ctx, cancel := context.WithTimeout(ctx, limit)
	defer cancel()
	return s.recordedSeconds(ctx, a, nil, look, due...)
}

// While due, edge allowance minus Go reservations is exactly as for a file
// still transcribing. Counting grows speech and metered together (the edge
// adds published metered seconds back), leaving one charge in monthly.
// Dropping removes only the kept reservation, as if the file never arrived.
func (s *Store) decideSpeech(ctx context.Context, uid string, d dueFile, repeat float64) (float64, error) {
	var seconds float64
	txErr := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if err := s.lockAdmission(ctx, tx, uid); err != nil {
			return err
		}
		if repeat > 0 {
			if _, err := tx.Exec(ctx, settleReservedSQL, uid, d.period, grantKey+d.period); err != nil {
				return err
			}
		}
		var fresh bool
		var kept float64
		err := tx.QueryRow(ctx, `UPDATE session_chunks SET metadata=(metadata-'speech_due')||
 CASE WHEN $4::float8>0 THEN jsonb_build_object('live_overlap_seconds',$4::float8) ELSE '{}'::jsonb END
 WHERE uid=$1 AND chunk_key=$2 AND settled_at=$3 AND state='complete' AND metadata ? 'speech_due'
 RETURNING speech_seconds,COALESCE(metadata->'fresh'='true'::jsonb,false),
 LEAST((metadata->>'free_reserved')::float8,speech_seconds)`, uid, d.key, d.settled, repeat).Scan(&seconds, &fresh, &kept)
		if err != nil {
			return err
		}
		if repeat == 0 {
			return recordSpeech(ctx, tx, uid, d.period, seconds, fresh, true)
		}
		_, err = tx.Exec(ctx, `UPDATE session_audio_reservations SET seconds=GREATEST(0,seconds-$3)
 WHERE uid=$1 AND request_key=$2`, uid, grantKey+d.period, kept)
		return err
	})
	return seconds, txErr
}

// overdueTime bounds one owner in ResolveOverdueSpeech, which nothing waits for.
const overdueTime = 10 * time.Second

const overdueOwnersSQL = `SELECT DISTINCT uid FROM session_chunks
 WHERE state='complete' AND metadata ? 'speech_due' AND uid>$1
 AND settled_at<=statement_timestamp()-interval '2 hours'
 ORDER BY uid LIMIT 10`

// ResolveOverdueSpeech checks idle owners without waiting for a usage publication.
// Replicas share the recording read receipt and decideSpeech consumes speech_due
// in the same transaction as the charge or refund. One caller per Store: its tick.
func (s *Store) ResolveOverdueSpeech(ctx context.Context) error {
	owners, err := s.overdueOwners(ctx)
	if err != nil {
		return err
	}
	var passErr error
	for _, uid := range owners {
		// A crowded owner costs thousands of reads, so one full look an hour.
		if last, ok := s.crowded[uid]; ok && s.Plans.Clock.Now().Sub(last) < time.Hour {
			continue
		}
		look := &recordingLook{limit: crowdedReads}
		if err := s.resolveSpeech(ctx, uid, overdueTime, look); err != nil {
			passErr = errors.Join(passErr, err)
		}
		if look.reads > recordedReads {
			s.noteCrowded(uid)
		}
	}
	return passErr
}

// noteCrowded keeps an hour of owners, all from this replica's own passes.
func (s *Store) noteCrowded(uid string) {
	now := s.Plans.Clock.Now()
	if s.crowded == nil {
		s.crowded = map[string]time.Time{}
	}
	maps.DeleteFunc(s.crowded, func(_ string, at time.Time) bool { return now.Sub(at) > time.Hour })
	s.crowded[uid] = now
}

func (s *Store) overdueOwners(ctx context.Context) ([]string, error) {
	rows, err := s.pool.Query(ctx, overdueOwnersSQL, s.speechAfter)
	if err != nil {
		return nil, err
	}
	owners, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return nil, err
	}
	// Advance even when every lookup is taken or inconclusive.
	s.speechAfter = ""
	if len(owners) == 10 {
		s.speechAfter = owners[len(owners)-1]
	}
	return owners, nil
}
