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
//
// When live reports AdmissionFenced (apix's admission-only routes: the shell's deletion
// gate admitted this tenant and the route is a pure read), the marker is not read again:
// the check is the gate's at admission, as Python's. The snapshot is otherwise the same.
func (s *Store) FencedRead(ctx context.Context, live Live, owner string, fn func(*Tx) error) error {
	if admittedAtGate(live) {
		return s.admittedRead(ctx, live, owner, fn)
	}
	_, err := s.fenced(ctx, live, owner, fn, firestore.ReadOnly)
	return err
}

// admissionFenced is a Live whose tenant the shell's deletion gate admitted on a route that
// takes that check alone (apix.Call on apix's admission-only list).
type admissionFenced interface{ AdmissionFenced() bool }

func admittedAtGate(live Live) bool {
	a, ok := live.(admissionFenced)
	return ok && a.AdmissionFenced()
}

// admittedRead is FencedRead's read-only snapshot without the in-transaction marker read.
func (s *Store) admittedRead(ctx context.Context, live Live, owner string, fn func(*Tx) error) error {
	if err := live.Err(); err != nil {
		return err
	}
	if live.Tenant() != owner {
		return ErrOwnerMismatch
	}
	return classify(s.client.RunTransaction(ctx, func(_ context.Context, tx *firestore.Transaction) error {
		if err := fn(&Tx{store: s, tx: tx, owner: owner}); err != nil {
			return err
		}
		return live.Err()
	}, firestore.ReadOnly))
}
