package sessionprivacy

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// CloseConversation stops a conversation's sessions from taking more audio, unless one still
// holds accepted audio or words it has not published. A v3 recording outlives the cards made from
// it, so deleting an early card must not erase speech the owner has not seen yet. Parked audio
// settles within its six-day deadline, and words that nothing could publish for a week stop waiting.
func (s Store) CloseConversation(ctx context.Context, uid, conversation string) (bool, error) {
	if !ValidID(uid) || !ValidID(conversation) {
		return false, errors.New("invalid conversation close identity")
	}
	var closed bool
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		// An admission holds this lock shared, so no audio joins between the check and the close.
		_, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock("+ownerLockKey+")", uid)
		if err != nil {
			return err
		}
		// Wait for a publication or a settling chunk before looking.
		if _, err = tx.Exec(ctx, "SELECT FROM sessions WHERE "+matchesPurge+" ORDER BY session_id FOR NO KEY UPDATE", uid, conversation); err != nil {
			return err
		}
		if err = tx.QueryRow(ctx, `SELECT NOT EXISTS (SELECT FROM sessions s WHERE s.`+matchesPurge+` AND s.deleted_at IS NULL
			AND (s.dirty_since>clock_timestamp()-interval '7 days' OR EXISTS (SELECT FROM session_chunks c
				WHERE c.uid=s.uid AND c.session_id=s.session_id AND c.state IN ('pending','reserved'))))`, uid, conversation).Scan(&closed); err != nil || !closed {
			return err
		}
		_, err = tx.Exec(ctx, "UPDATE sessions SET closed_at=clock_timestamp() WHERE closed_at IS NULL AND deleted_at IS NULL AND "+matchesPurge, uid, conversation)
		return err
	})
	return closed && err == nil, err
}
