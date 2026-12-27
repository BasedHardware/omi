package sessionstore

import (
	"context"
	"strings"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// ValidBackfillAttempt checks the format of the content key and the bp_go_ attempt handle.
func ValidBackfillAttempt(content, handle string) bool {
	digest, ok := strings.CutPrefix(handle, "bp_go_")
	return ok && ValidKey(session.IdempotencyKey(content)) && ValidKey(session.IdempotencyKey(digest))
}

// CloseBackfill orders a retry or cancellation against recordUpload. A committed
// upload always wins. Never seal the tenant or infer a refusal from a missing row.
func (s *Store) CloseBackfill(ctx context.Context, a queue.Admitting, content, handle string) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	if !ValidBackfillAttempt(content, handle) {
		return false, session.ErrInvalid
	}
	uid := a.Tenant()
	closed := false
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if err := s.lockSeal(ctx, tx, uid); err != nil {
			return err
		}
		var committed, conflict bool
		if err := tx.QueryRow(ctx, `SELECT COALESCE(bool_or(committed),false),COALESCE(bool_or(handle<>$3),false)
          FROM session_external_receipts WHERE uid=$1 AND content_id=$2`, uid, content, handle).Scan(&committed, &conflict); err != nil {
			return err
		}
		if conflict {
			return ErrReceiptConflict
		}
		if committed {
			return nil
		}
		if _, err := tx.Exec(ctx, `INSERT INTO session_backfill_closures(uid,content_id,handle)
          VALUES($1,$2,$3) ON CONFLICT DO NOTHING`, uid, content, handle); err != nil {
			return err
		}
		// Existing privacy cleanup owns uncommitted multipart objects.
		if _, err := tx.Exec(ctx, `UPDATE session_external_receipts SET cancelled=true
          WHERE uid=$1 AND content_id=$2 AND handle=$3 AND NOT committed`, uid, content, handle); err != nil {
			return err
		}
		closed = true
		return nil
	})
	return closed && err == nil, err
}
