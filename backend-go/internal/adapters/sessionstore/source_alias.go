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

// A device match can outlive the native purge. A witnessed target plus
// an explicit notice is conclusive even if the document is gone.
func (s *Store) deviceNotice(ctx context.Context, tx pgx.Tx, a queue.Admitting, row session.Session, target session.Conversation, err error) error {
	if row.Kind != session.ExternalUpload || row.Metadata.ConversationID != "" || !target.Live ||
		target.ID == "" || (err != nil && !errors.Is(err, session.ErrMissingBinding)) {
		return err
	}
	var source bool
	var enqueued time.Time
	readErr := tx.QueryRow(ctx, `SELECT (to_jsonb(p)->>'v3_source')::boolean IS TRUE,enqueued_at FROM session_privacy_purges p
        WHERE uid=$1 AND conversation_id=$2 AND NOT inferred`, row.UID, target.ID).Scan(&source, &enqueued)
	if errors.Is(readErr, pgx.ErrNoRows) {
		return err
	}
	if readErr != nil {
		return readErr
	}
	if source {
		if guardErr := protectSourceAlias(ctx, tx, row); guardErr != nil {
			return guardErr
		}
	} else if s.AwaitDeviceSource != nil {
		// An unrelated initialization may have enqueued a regular purge
		// after the source closed but before the scoped notice arrived.
		pending, checkErr := s.AwaitDeviceSource(ctx, a, target.ID, enqueued)
		if checkErr != nil {
			return checkErr
		}
		if pending {
			return session.ErrMissingBinding
		}
	}
	return session.InitializationDeletionError{ID: row.ID}
}
