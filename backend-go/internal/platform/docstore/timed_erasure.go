package docstore

import (
	"context"
	"errors"
	"time"

	"cloud.google.com/go/firestore"
)

// The accounts whose speech no timer erases (backend/database/timed_erasure_keeps.py). Operators send the whole list.
const (
	timedErasureKeeps = "timed_erasure_keeps"
	timedErasureSent  = "_sent"
	timedErasureFresh = 3 * 24 * time.Hour
)

// ErrNoTimedErasureList means that nobody has sent the list lately, so no timer may erase anything.
var ErrNoTimedErasureList = errors.New("docstore: no fresh list of accounts to keep from timed erasure")

// ErrDeletionMarkGone means that a deletion has no mark any more. Its speech is then neither shown nor erased.
var ErrDeletionMarkGone = errors.New("docstore: the mark of a deletion is gone")

// TimedErasureKept reports whether the owner is on the list. Any error means that nothing may be erased by a timer.
func (s *Store) TimedErasureKept(ctx context.Context, uid string, now time.Time) (bool, error) {
	ref, err := Doc(timedErasureKeeps, uid)
	if err != nil {
		return false, err
	}
	rows, err := s.client.GetAll(ctx, []*firestore.DocumentRef{s.client.Doc(ref.path), s.client.Collection(timedErasureKeeps).Doc(timedErasureSent)})
	if err != nil {
		return false, classify(err)
	}
	if rows[0].Exists() {
		return true, nil
	}
	sentAt, known := rows[1].Data()["sent_at"].(time.Time)
	if !known || now.Sub(sentAt) >= timedErasureFresh {
		return false, ErrNoTimedErasureList
	}
	return false, nil
}
