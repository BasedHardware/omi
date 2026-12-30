package sessionstore

import (
	"context"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// setHeldAside sets the repeats among the held audio aside, so that they use none of the allowance.
func setHeldAside(ctx context.Context, tx pgx.Tx, uid string, aside []string, seconds []float64, out *PaidRelease) error {
	rows, err := tx.Query(ctx, setAsideHeldSQL+` RETURNING r.seconds,c.capture_end_s-c.capture_start_s`, uid, aside, seconds)
	if err != nil {
		return err
	}
	var repeat, whole float64
	_, err = pgx.ForEachRow(rows, []any{&repeat, &whole}, func() error {
		out.Recorded++
		out.RecordedSeconds += repeat
		out.LeftSeconds += whole - repeat
		return nil
	})
	return err
}

// releaseChosen unparks what the plan covers and the owner's recordings do not have, and records the
// answer for a replay. OverLimit counts what recorded does not say.
func releaseChosen(ctx context.Context, tx pgx.Tx, uid, digest string, plan AudioPlan, remaining, rate float64, recorded map[session.IdempotencyKey]float64) (done PaidRelease, err error) {
	aside, seconds, wanted := splitCompared(recorded)
	if err = setHeldAside(ctx, tx, uid, aside, seconds, &done); err != nil {
		return done, err
	}
	var waiting bool
	err = tx.QueryRow(ctx, releaseHeldSQL, uid, plan.paid(), remaining, plan.PaidUntil, rate, plan.period(), nil, append([]string{}, wanted...)).
		Scan(&waiting, &done.Seconds, &done.Chunks, &done.OverLimit)
	if err != nil {
		return done, err
	}
	switch {
	case done.Seconds > 0:
		done.State = "processing"
	case done.OverLimit > 0:
		// It was not compared, so the choice is still open: a retry with the same key is judged afresh.
		done.State = "waiting_choice"
		return done, nil
	case waiting:
		done.State = "capped"
	default:
		done.State = "none"
	}
	// The request row only answers a replay; the seconds go to the month's
	// receipt, where settling can give back what they did not use.
	if !plan.paid() && done.Seconds > 0 {
		if err := reserve(ctx, tx, uid, grantKey+plan.period(), plan.period(), "processing", done.Seconds); err != nil {
			return done, err
		}
	}
	return done, reserve(ctx, tx, uid, digest, plan.period(), done.State, 0)
}

// chosenRead bounds the lookup of a release that a call asked for. Its route has five seconds.
const chosenRead = 2 * time.Second

// compareChosen is recordedSeconds in the order of the release: a finite allowance goes to the newest
// audio. A lookup that fails says nothing, so what can show a repeat stays held for the next call.
func (s *Store) compareChosen(ctx context.Context, a queue.Admitting, paid bool) map[session.IdempotencyKey]float64 {
	if s.Plans == nil || s.Plans.Docs == nil {
		return nil
	}
	ctx, cancel := context.WithTimeout(ctx, chosenRead)
	defer cancel()
	recorded, err := s.recordedSeconds(ctx, a, checkedCopies{}, &recordingLook{limit: recordedReads, newest: !paid})
	if err != nil && s.observeReleaseFailed != nil {
		s.observeReleaseFailed()
	}
	return recorded
}
