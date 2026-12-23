package sessionstore

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A recovered device match can be known only to Firestore when the native
// source is erased. Protect the provisional session's exact keys before
// deleteInitialization could publish an ordinary purge under its own ID.
func protectSourceAlias(ctx context.Context, tx pgx.Tx, row session.Session) error {
	var locked bool
	if err := tx.QueryRow(ctx, `SELECT pg_try_advisory_xact_lock(`+pg.SessionPrivacyLockKey+`)`, row.UID).Scan(&locked); err != nil {
		return err
	}
	if !locked {
		return session.ErrMissingBinding
	}
	alias, err := tx.Exec(ctx, `INSERT INTO session_privacy_purges(uid,conversation_id,v3_source,capture_start_s,capture_end_s)
        SELECT uid,session_id,true,capture_start_s,capture_end_s FROM sessions s
        WHERE uid=$1 AND session_id=$2 AND conversation_id IS NULL AND target_conversation_id='' AND deleted_at IS NULL
        AND NOT EXISTS(SELECT FROM session_external_receipts WHERE uid=$1 AND NOT committed)
        ON CONFLICT(uid,conversation_id) DO NOTHING`, row.UID, row.ID)
	if err != nil {
		return err
	}
	if alias.RowsAffected() != 1 {
		return session.ErrMissingBinding
	}
	return pg.QuarantineSourceOriginals(ctx, tx, row.UID, row.ID, `SELECT chunk_key FROM session_chunks WHERE uid=$1 AND session_id=$2`)
}
