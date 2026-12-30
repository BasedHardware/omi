package sessionstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type emptyDiscarder interface {
	DiscardEmpty(context.Context, queue.Admitting, session.Session) error
}

// discardEmpty removes a processing placeholder after all chunks finish
// without text. A real deletion remains a separate admission tombstone.
func (s *Store) discardEmpty(ctx context.Context, a queue.Admitting, id string, writer session.ConversationWriter) (err error) {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer rollbackSession(ctx, tx, &err)
	// Lock before reading. A read that waited for a joining chunk would still see
	// the chunks from before it, and close the session over that chunk.
	if _, err = tx.Exec(ctx, "SELECT FROM sessions WHERE uid=$1 AND session_id=$2 FOR NO KEY UPDATE", a.Tenant(), id); err != nil {
		return err
	}
	row, _, err := readSession(ctx, tx, a.Tenant(), id, true)
	if err != nil || !row.DrainedEmpty || !row.DeletedAt.IsZero() || row.Empty {
		return err
	}
	held, err := s.preserveEmptyRecording(ctx, tx, a, row, writer)
	if err != nil {
		return err
	}
	if held {
		return tx.Commit(ctx)
	}
	if row.ConversationID != "" {
		err = discardPlaceholder(ctx, a, row, writer)
		if errors.Is(err, session.ErrDeleted) {
			if err = endLost(ctx, tx, row, err); err != nil {
				return err
			}
			return tx.Commit(ctx)
		}
		if err != nil {
			return err
		}
	}
	_, err = tx.Exec(ctx, "UPDATE sessions SET empty_at=clock_timestamp(),conversation_id=NULL WHERE uid=$1 AND session_id=$2", row.UID, id)
	if err != nil {
		return err
	}
	return s.commitEmpty(ctx, tx, a, row)
}

func discardPlaceholder(ctx context.Context, a queue.Admitting, row session.Session, writer session.ConversationWriter) error {
	discard, ok := writer.(emptyDiscarder)
	if !ok {
		return session.ErrInvalid
	}
	return discard.DiscardEmpty(ctx, a, row)
}

// Keep unresolved native parts open before considering a failed recording card.
func (s *Store) preserveEmptyRecording(ctx context.Context, tx pgx.Tx, a queue.Admitting, row session.Session, writer session.ConversationWriter) (bool, error) {
	held, err := keepUnresolvedRecording(ctx, tx, row)
	if err != nil || held || row.ConversationID == "" || !s.RecordingReads {
		return held, err
	}
	return publishFailure(ctx, tx, a, row, writer)
}
