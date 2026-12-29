package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// heldReleaseTime bounds a release that an upload or a settlement waits for.
const heldReleaseTime = 3 * time.Second

// releaseSettled gives the seconds left in a month to the owner's held audio, while the latest signed decision is
// current: after an upload brought one, and after a settled chunk did not use all it reserved. The month is the one
// that upload or chunk was charged to, which just after midnight can be the last. It never undoes either: the next
// one retries a miss.
func (s *Store) releaseSettled(ctx context.Context, a queue.Admitting, period string) {
	if s.Plans == nil || s.Plans.Clock == nil {
		return
	}
	ctx, cancel := context.WithTimeout(ctx, heldReleaseTime)
	defer cancel()
	// Nothing else shows a release that keeps failing.
	if err := s.releaseFitting(ctx, a, period); err != nil && s.observeReleaseFailed != nil {
		s.observeReleaseFailed()
	}
}

// releaseReplayed is releaseSettled for a settlement made outside the owner's scope.
func (s *Store) releaseReplayed(ctx context.Context, uid, period string) {
	if err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		s.releaseSettled(ctx, sc.Admitting(), period)
		return nil
	}); err != nil && s.observeReleaseFailed != nil {
		s.observeReleaseFailed()
	}
}

// heldFitsSQL is true when some held audio is as short as the seconds left. Which one is the oldest that no
// conversation has takes a read of Firestore, so this first spares that read when nothing could be released.
// heldChunk is releaseHeldSQL's own condition, so a hold that ran out and waits for a worker to close it is in neither.
const heldFitsSQL = `SELECT EXISTS (SELECT` + ownerCoverable + ` AND ` + heldChunk + ` AND c.capture_end_s-c.capture_start_s<=$4)`

// setAsideHeldSQL leaves alone what another release took up since it was compared.
const setAsideHeldSQL = setAsideSQL + ` AND c.state='pending' AND ` + parkedChunk

// releaseFitting sets aside the held audio that the owner's conversations already have, whatever its length, and then
// releases the oldest of the rest that the seconds left cover and charges it to the month. Admission reserves clip
// length, so audio can be held behind seconds that settling later gives back.
func (s *Store) releaseFitting(ctx context.Context, a queue.Admitting, period string) error {
	uid := a.Tenant()
	fits := false
	err := s.withLeft(ctx, uid, period, func(tx pgx.Tx, left float64) error {
		return tx.QueryRow(ctx, heldFitsSQL, uid, s.locked.From, s.locked.Until, left).Scan(&fits)
	})
	if err != nil || !fits {
		return err
	}
	recorded, err := s.recordedSeconds(ctx, a, nil, &recordingLook{limit: recordedReads}) // reads Firestore, so outside the lock
	if errors.Is(err, errReadTaken) {
		return nil // the next settlement or upload tries again
	}
	if err != nil {
		return err
	}
	return s.releaseCompared(ctx, uid, period, recorded)
}

// splitCompared parts the chunks whose seconds a conversation has from those that nothing has.
func splitCompared(recorded map[session.IdempotencyKey]float64) (aside []string, seconds []float64, wanted []string) {
	for key, repeat := range recorded {
		if repeat > 0 {
			aside, seconds = append(aside, string(key)), append(seconds, repeat)
		} else {
			wanted = append(wanted, string(key))
		}
	}
	return aside, seconds, wanted
}

func (s *Store) releaseCompared(ctx context.Context, uid, period string, recorded map[session.IdempotencyKey]float64) error {
	aside, seconds, wanted := splitCompared(recorded)
	return s.withLeft(ctx, uid, period, func(tx pgx.Tx, left float64) error {
		if _, err := tx.Exec(ctx, setAsideHeldSQL, uid, aside, seconds); err != nil || len(wanted) == 0 {
			return err
		}
		var waiting bool
		var charged float64
		var chunks, unread int64
		if err := tx.QueryRow(ctx, releaseHeldSQL, uid, false, left, 0, PaidReleaseRate, period, wanted, nil).
			Scan(&waiting, &charged, &chunks, &unread); err != nil || charged <= 0 {
			return err
		}
		return reserve(ctx, tx, uid, grantKey+period, period, "processing", charged)
	})
}

// withLeft runs do under the tenant lock with the seconds the owner has left in the month, unless none are, they are
// unknown, or the owner is funded: held audio of a funded owner has its own release.
func (s *Store) withLeft(ctx context.Context, uid, period string, do func(tx pgx.Tx, left float64) error) error {
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if err := s.lockAdmission(ctx, tx, uid); err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, settleReservedSQL, uid, period, grantKey+period); err != nil {
			return err
		}
		left, known, err := ownerLeft(ctx, tx, uid, period, s.Plans.Clock.Now())
		if err != nil || !known || left <= 0 || left > fundedSeconds/10 {
			return err
		}
		return do(tx, left)
	})
}
