package sessionstore

import (
	"cmp"
	"context"
	"errors"
	"slices"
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

// A monthly reservation is required for speech_due. Keep the scan clock
// separate from the recording read shared with held audio. Both clocks
// live with the owner and are excluded from every allowance sum.
const takeScanSQL = `INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds)
 SELECT $1,'claimat:speech_due','','none',extract(epoch FROM statement_timestamp())
 WHERE EXISTS(SELECT FROM session_audio_reservations WHERE uid=$1 AND request_key LIKE 'monthly:%')
 ON CONFLICT(uid,request_key) DO UPDATE SET seconds=excluded.seconds
 WHERE session_audio_reservations.seconds<=excluded.seconds-60`

// resolveSpeech is best effort. Leave time for the receipt read even if the
// conversation query times out, and keep the owner erasure fence across both stores.
func (s *Store) resolveSpeech(ctx context.Context, uid string) error {
	ctx, cancel := context.WithTimeout(ctx, heldReleaseTime)
	defer cancel()
	// Reserve the erasure barrier first. A busy replica returns committed
	// receipts without borrowing either the worker or the vendor pool for the scan.
	pool := cmp.Or(s.DueReads, s.pool)
	run := func(sc *queue.Scope) error {
		tag, err := pool.Exec(ctx, takeScanSQL, uid)
		if err != nil || tag.RowsAffected() == 0 {
			return err
		}
		rows, err := pool.Query(ctx, dueSQL, uid)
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
		// Keep the held-file query and any subsequent decisions off the
		// vendor pool as well. Only the erasure barrier spans Firestore.
		scan := New(pool, s.queue)
		scan.Plans, scan.observeRepeat = s.Plans, s.observeRepeat
		recorded, err := scan.compareDue(ctx, sc.Admitting(), due)
		if errors.Is(err, errReadTaken) {
			return nil
		}
		// An incomplete read cannot prove a file is new.
		return scan.applyDue(ctx, uid, due, recorded)
	}
	if s.DueTenants == nil {
		return s.queue.Tenant(ctx, uid, run)
	}
	err := s.DueTenants.Tenant(ctx, 100*time.Millisecond, uid, run)
	if errors.Is(err, queue.ErrDeferred) {
		return nil
	}
	return err
}

func (d dueFile) outcome(repeat float64, checked, progress bool) string {
	switch {
	case repeat > 0:
		return "repeat"
	case checked && d.pastGrace:
		return "counted"
	case d.expiredProof && !progress:
		return "waived_unproven_old"
	default:
		return "waiting"
	}
}

func (s *Store) applyDue(ctx context.Context, uid string, due []dueFile, recorded map[session.IdempotencyKey]float64) error {
	// A bounded read can stop after 40 windows or 800 conversations.
	// If this pass clears any due rows, retry the untouched tail on the
	// next pass. A single crowded window must not block an owner forever.
	progress := slices.ContainsFunc(due, func(d dueFile) bool {
		repeat, checked := recorded[d.key]
		return checked && (repeat > 0 || d.pastGrace)
	})
	freed := map[string]bool{}
	for _, d := range due {
		repeat, checked := recorded[d.key]
		delete(recorded, d.key)
		outcome := d.outcome(repeat, checked, progress)
		var seconds float64
		if outcome != "waiting" {
			var err error
			refund := outcome != "counted"
			seconds, err = s.decideSpeech(ctx, uid, d, repeat, refund)
			if errors.Is(err, pgx.ErrNoRows) {
				continue
			}
			if err != nil {
				return err
			}
			if refund {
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
func (s *Store) compareDue(ctx context.Context, a queue.Admitting, due []dueFile) (map[session.IdempotencyKey]float64, error) {
	if s.Plans == nil || s.Plans.Docs == nil {
		return map[session.IdempotencyKey]float64{}, nil
	}
	ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	return s.recordedSeconds(ctx, a, nil, due...)
}

// While due, edge allowance minus Go reservations is exactly as for a file
// still transcribing. Counting grows speech and metered together (the edge
// adds published metered seconds back), leaving one charge in monthly.
// Dropping removes only the kept reservation, as if the file never arrived.
func (s *Store) decideSpeech(ctx context.Context, uid string, d dueFile, repeat float64, refund bool) (float64, error) {
	var seconds float64
	txErr := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if err := s.lockAdmission(ctx, tx, uid); err != nil {
			return err
		}
		if refund {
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
		if !refund {
			return recordSpeech(ctx, tx, uid, d.period, seconds, fresh, true)
		}
		_, err = tx.Exec(ctx, `UPDATE session_audio_reservations SET seconds=GREATEST(0,seconds-$3)
 WHERE uid=$1 AND request_key=$2`, uid, grantKey+d.period, kept)
		return err
	})
	return seconds, txErr
}
