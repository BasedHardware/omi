// Package apigate is the HTTP shell's account-deletion gate over Firestore: it reads
// account_deletions/{uid}, the marker the Python backend writes
// (backend/database/account_deletion_marker.py:29-34), and hands the shell what it found.
//
// The decision is not made here. apix/rules.Gate decides, with Python's rule; this adapter
// only reads. A failed read is returned as an error, never as "no marker": the shell then
// refuses the request (docs/ports/apix/DESIGN.md, "Implicit state").
//
// There is no cache. Every tenant read and write a handler makes through docstore.Fenced
// reads the marker again inside its own transaction; that read, not this one, is what stops
// a write for an account being deleted.
package apigate

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// statusField is the marker's state field (backend/database/account_deletion_marker.py:109).
const statusField = "wipe_status"

// readinessTenant is the marker the readiness probe reads. No account has this id.
const readinessTenant = "apix-readiness-probe"

// Gate implements apix.Gate.
type Gate struct{ store *docstore.Store }

// New returns the gate over an open store.
func New(store *docstore.Store) (*Gate, error) {
	if store == nil {
		return nil, errors.New("apigate: a store is required")
	}
	return &Gate{store: store}, nil
}

// Status reads the tenant's deletion marker. A marker document with no fields exists: the
// shell treats it as a malformed marker, which blocks.
func (g *Gate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	fields, err := g.store.ReadDeletionMarker(ctx, tenant)
	if err != nil {
		return apix.Marker{}, err
	}
	if fields == nil {
		return apix.Marker{}, nil
	}
	return apix.Marker{Exists: true, Status: fields[statusField]}, nil
}

// Ready reports whether the marker collection can be read, for Server.AddReadiness.
func (g *Gate) Ready(ctx context.Context) error {
	_, err := g.store.ReadDeletionMarker(ctx, readinessTenant)
	return err
}
