// Package accountreadsstore reads the owner's account state for the account-reads unit.
// Every method reads one document per Python read, never inside a fenced transaction:
// the shell's deletion gate already ran, and Python reads these documents directly.
package accountreadsstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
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

// Deletion reads account_deletions/{uid}, the legal hold of an account that waits for its
// deletion, and the held-audio and processing-backlog summaries, as account_deletion_status does.
func (s *Store) Deletion(ctx context.Context, c apix.Call) (userstail.Deletion, error) {
	var d userstail.Deletion
	var err error
	if d.Marker, err = s.docs.ReadDeletionMarker(ctx, c.Tenant()); err != nil {
		return d, err
	}
	if userstail.AwaitsDeletion(d.Marker["wipe_status"]) {
		hold, _, unread := s.docs.ReadSupportRecord(ctx, "legal_holds", c.Tenant())
		// A hold that can't be read counts as one.
		d.OnHold = unread != nil || !docstore.DeletionState{Hold: hold}.HoldClear()
	}
	if d.Held, err = s.child(ctx, c, "stt_cap_hold_summary", "current"); err != nil {
		return d, err
	}
	d.Backlog, err = s.child(ctx, c, "processing_backlog", "current")
	return d, err
}

func (s *Store) child(ctx context.Context, c apix.Call, collection, id string) (map[string]any, error) {
	var d map[string]any
	found, err := s.docs.ReadGuarded(ctx, c, c.Tenant(), collection, id, &d)
	if !found {
		d = nil
	}
	return d, err
}
