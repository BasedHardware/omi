package sessionstore

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// releaseSettled gives the seconds a settled chunk did not use to the owner's held audio, while the latest
// signed decision is current. It never undoes the settlement: the next one, or an upload, retries a miss.
func (s *Store) releaseSettled(ctx context.Context, uid string) {
	if s.Plans == nil || s.Plans.Clock == nil {
		return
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
		return releaseFitting(ctx, tx, uid, period, left)
	})
	if err != nil {
		// The audio stays held, and the next settlement or upload tries again.
		// Nothing else shows a release that keeps failing.
		if s.observeReleaseFailed != nil {
			s.observeReleaseFailed()
		}
	}
}
