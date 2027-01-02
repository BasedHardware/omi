package sessionstore

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A mixed admission may bind a new part before updating a repeat. Share
// the admission barrier before taking the part, never during receipt replay
// (which already holds the part). Use the parameter on both keys because
// the tenant and chunk columns have different collations.
const shareNativeAdmissionSQL = `SELECT FROM queue_tenants t
 WHERE t.uid=$1 AND EXISTS (SELECT FROM session_chunks c
  WHERE c.uid=$1 AND c.chunk_key=$2 AND c.kind='native_record') FOR SHARE OF t`

func shareNativeAdmission(ctx context.Context, tx pgx.Tx, uid string, key session.IdempotencyKey) error {
	_, err := tx.Exec(ctx, shareNativeAdmissionSQL, uid, key)
	return err
}

// A zero-revision session with no active leases is discarded by either
// publisher. Keep a clean revision to bind later parts to this recording.
// It acknowledges no chunk, publishes nothing and cannot promote Finish.
func keepRecording(ctx context.Context, tx pgx.Tx, uid, sid string) (bool, error) {
	tag, err := tx.Exec(ctx, `UPDATE sessions SET revision=1,flushed=1
        WHERE uid=$1 AND session_id=$2 AND kind='native_record' AND revision=0
          AND deleted_at IS NULL AND closed_at IS NULL AND empty_at IS NULL`, uid, sid)
	return tag.RowsAffected() == 1, err
}

// An older pod can settle a final GPU failure without a revision.
// Preserve that session for the next part of the same recording.
func keepUnresolvedRecording(ctx context.Context, tx pgx.Tx, row session.Session) (bool, error) {
	if row.Kind != session.NativeRecord {
		return false, nil
	}
	var pending bool
	err := tx.QueryRow(ctx, `SELECT EXISTS(SELECT FROM session_chunks WHERE uid=$1 AND session_id=$2
        AND kind='native_record' AND route='gpu' AND state='complete'
        AND result IS NULL AND result_revision IS NULL)`, row.UID, row.ID).Scan(&pending)
	if err != nil || !pending {
		return false, err
	}
	return keepRecording(ctx, tx, row.UID, row.ID)
}
