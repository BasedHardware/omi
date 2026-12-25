package sessionstore

import (
	"cmp"
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// How long one release may compare held audio with the owner's recordings. A phone waits for
// its upload. What an upload has no time for, the settlement of that upload's chunks compares.
const (
	uploadRead  = time.Second
	releaseRead = 2 * time.Second
)

var errNotCompared = errors.New("held audio could not be compared with the owner's recordings")

// setAsideHeldSQL is setAsideSQL for audio that is still held.
const setAsideHeldSQL = setAsideSQL + ` AND c.state='pending' AND ` + parkedChunk + ` AND ` + unexpired + `
 RETURNING r.seconds,c.capture_end_s-c.capture_start_s`

// compareHeld is recordedSeconds for audio still held, within limit. What it could not read
// is absent, so it stays held for the next call.
func (s *Store) compareHeld(ctx context.Context, a queue.Admitting, newest bool, limit time.Duration) map[session.IdempotencyKey]float64 {
	ctx, cancel := context.WithTimeout(ctx, cmp.Or(s.compareLimit, limit))
	defer cancel()
	recorded, err := s.recordedSeconds(ctx, a, nil, newest)
	if err != nil {
		s.releaseMissed()
	}
	return recorded
}

// releaseHeld sets the repeats among the held audio aside, so that they use none of the
// allowance, and then runs releaseHeldSQL with args. OverLimit counts what was not compared.
func releaseHeld(ctx context.Context, tx pgx.Tx, recorded map[session.IdempotencyKey]float64, uid string, args ...any) (waiting bool, out PaidRelease, err error) {
	compared, aside, repeats := []string{}, []string{}, []float64{}
	for key, seconds := range recorded {
		if compared = append(compared, string(key)); seconds > 0 {
			aside, repeats = append(aside, string(key)), append(repeats, seconds)
		}
	}
	if len(aside) > 0 {
		var rows pgx.Rows
		if rows, err = tx.Query(ctx, setAsideHeldSQL, uid, aside, repeats); err != nil {
			return false, out, err
		}
		var seconds, whole float64
		if _, err = pgx.ForEachRow(rows, []any{&seconds, &whole}, func() error {
			out.Recorded++
			out.RecordedSeconds += seconds
			out.LeftSeconds += whole - seconds
			return nil
		}); err != nil {
			return false, out, err
		}
	}
	err = tx.QueryRow(ctx, releaseHeldSQL, append(append([]any{uid}, args...), compared)...).
		Scan(&waiting, &out.Seconds, &out.Chunks, &out.OverLimit)
	return waiting, out, err
}

// releaseSettled gives the seconds a settled chunk did not use to the owner's held audio, while the latest
// signed decision is current. It never undoes the settlement: the next one, or an upload, retries a miss.
func (s *Store) releaseSettled(ctx context.Context, a queue.Admitting) {
	if s.releaseLeft(ctx, a.Tenant(), nil) > 0 {
		s.releaseCompared(ctx, a, releaseRead)
	}
}

// releaseReplayed is releaseSettled for a settlement made outside the owner's scope. An owner
// being erased has nothing to release.
func (s *Store) releaseReplayed(ctx context.Context, uid string) {
	if err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		s.releaseSettled(ctx, sc.Admitting())
		return nil
	}); err != nil && !errors.Is(err, queue.ErrErased) {
		s.releaseMissed()
	}
}

// releaseCompared gives the owner's remaining seconds to the held audio that no recording has. It
// runs after the commit of the upload or settlement that found audio to compare, and never undoes it.
func (s *Store) releaseCompared(ctx context.Context, a queue.Admitting, limit time.Duration) {
	if recorded := s.compareHeld(ctx, a, false, limit); len(recorded) > 0 {
		s.releaseLeft(ctx, a.Tenant(), recorded)
	}
}

// releaseLeft releases what the owner's remaining seconds cover. unread is releaseFitting's.
func (s *Store) releaseLeft(ctx context.Context, uid string, recorded map[session.IdempotencyKey]float64) (unread int64) {
	if s.Plans == nil || s.Plans.Clock == nil {
		return 0
	}
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if err := s.lockAdmission(ctx, tx, uid); err != nil {
			return err
		}
		plan := AudioPlan{Now: s.Plans.Clock.Now()}
		period := plan.period()
		if _, err := tx.Exec(ctx, settleReservedSQL, uid, period, grantKey+period); err != nil {
			return err
		}
		left, known, err := ownerLeft(ctx, tx, uid, plan)
		if err != nil || !known || left > fundedSeconds/10 {
			return err // a funded owner's held audio has its own release
		}
		unread, err = releaseFitting(ctx, tx, uid, period, left, recorded)
		return err
	})
	if err != nil {
		s.releaseMissed()
		return 0
	}
	return unread
}

// releaseMissed counts held audio that could not be released. It stays held, and the next
// settlement or upload tries again. Nothing else shows a release that keeps failing.
func (s *Store) releaseMissed() {
	if s.observeReleaseFailed != nil {
		s.observeReleaseFailed()
	}
}
