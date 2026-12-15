// Package accountreadsstore reads the owner's account state for the account-reads unit.
// Every method reads one document per Python read, never inside a fenced transaction:
// the shell's deletion gate already ran, and Python reads these documents directly.
package accountreadsstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Store implements userstail.AccountReadsPorts.
type Store struct{ docs *docstore.Store }

// New binds the reads to apid's shared Firestore client.
func New(docs *docstore.Store) *Store { return &Store{docs: docs} }

// Control returns users/{uid}/account_cutover/state, or nil when it is absent.
func (s *Store) Control(ctx context.Context, c apix.Call) (map[string]any, error) {
	return s.child(ctx, c, "account_cutover", "state")
}

func (s *Store) child(ctx context.Context, c apix.Call, collection, id string) (map[string]any, error) {
	var d map[string]any
	found, err := s.docs.ReadGuarded(ctx, c, c.Tenant(), collection, id, &d)
	if !found {
		d = nil
	}
	return d, err
}
