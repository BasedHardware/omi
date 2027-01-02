package sessionstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// RecordingOffer describes a framed upload and its optional custody proof.
type RecordingOffer struct {
	Readback []PartReadback          `json:"readback"`
	Edges    []float64               `json:"edges"`
	Windows  []rules.RecordingWindow `json:"windows"`
	Deleted  []rules.RecordingWindow `json:"deleted"`
	Trusted  bool                    `json:"trusted"`
}

// OfferRecording checks both explicit and time-only privacy fences. This plan
// is never a custody receipt. The edge owns the transaction with the object manifest.
func (s *Store) OfferRecording(ctx context.Context, uid string, o RecordingOffer, check func(context.Context, pgx.Tx, string, []pg.SessionCapture) error) ([]rules.RecordingCut, error) {
	cuts, ok := rules.RecordingCuts(o.Edges, o.Windows, o.Deleted, o.Trusted)
	if !ok {
		return nil, errors.New("unproven recording")
	}
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", uid); err != nil {
			return err
		}
		return check(ctx, tx, uid, recordingCaptures(o.Edges, cuts))
	})
	return cuts, err
}
