package docstore

import (
	"context"

	"cloud.google.com/go/firestore"
)

// FencedRead runs fn in one read-only transaction that has first read owner's deletion
// marker. Every read in fn sees the snapshot in which the marker allowed access, and the
// transaction takes no locks, so a per-socket settings or pre-write check never contends
// with the owner's writers. It returns ErrOwnerDeleting when the marker forbids access, and
// an unavailable authority as an error: neither is ever read as "allowed". fn must not
// write; Firestore refuses a write in a read-only transaction.
func (s *Store) FencedRead(ctx context.Context, live Live, owner string, fn func(*Tx) error) error {
	_, err := s.fenced(ctx, live, owner, fn, firestore.ReadOnly)
	return err
}
