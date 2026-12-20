package sessionstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// The SQL update still compares the same Finish and eligibility after the read.
func (s *Store) finishAllowed(ctx context.Context, a queue.Admitting, id, finish string) (bool, error) {
	if s.NativeDocs == nil {
		return true, nil
	}
	var target string
	err := s.pool.QueryRow(ctx, `SELECT COALESCE(conversation_id,target_conversation_id) FROM sessions
 WHERE uid=$1 AND session_id=$2 AND finish=$3::jsonb AND finished_at IS NULL AND deleted_at IS NULL`, a.Tenant(), id, finish).Scan(&target)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	err = s.NativeDocs.ReadTenant(ctx, a, func(tx docstore.TenantReadTx) error {
		var row map[string]any
		if _, readErr := tx.Get([]string{"conversations", target}, &row); readErr != nil {
			return readErr
		}
		if session.RetainedCapture(row) {
			return session.ErrRetained
		}
		return nil
	})
	if errors.Is(err, session.ErrRetained) {
		return false, nil
	}
	return err == nil, err
}
