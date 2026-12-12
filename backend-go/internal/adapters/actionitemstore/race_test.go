package actionitemstore_test

import (
	"errors"
	"fmt"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The fence row is the owner's deletion marker. Every write of this package reads it first,
// inside its own transaction, so a write and the marker are serialized by Firestore: once
// the marker's write has returned, no write that began earlier can still commit.
func TestNoWriteCommitsAfterTheDeletionMarkerDoes(t *testing.T) {
	t.Parallel()
	b := open(t)
	const writers = 8
	for i := range writers {
		b.seed(t, fmt.Sprintf("row%d", i), map[string]any{"sort_order": int64(0)})
	}
	bump := func(_ string, found bool, current rules.Fields) (rules.Write, error) {
		if !found {
			return rules.Write{}, errMissing
		}
		order, counted := current["sort_order"].(int64)
		if !counted {
			return rules.Write{}, errMissing
		}
		return rules.Update(current, rules.Fields{"sort_order": order + 1}, b.now), nil
	}
	started := make(chan struct{}, writers)
	last := make([]error, writers)
	var group sync.WaitGroup
	for i := range writers {
		group.Go(func() {
			id := fmt.Sprintf("row%d", i)
			for n := 0; ; n++ {
				_, err := b.store.Mutate(t.Context(), b.call, rules.MutationReorder, []string{id}, actionitems.MutationOptions{}, bump)
				if n == 0 {
					started <- struct{}{}
				}
				if errors.Is(err, actionitemstore.ErrContention) {
					continue
				}
				if err != nil {
					last[i] = err
					return
				}
			}
		})
	}
	for range writers {
		<-started
	}
	b.docs.Mark(t, b.uid, map[string]any{"wipe_status": "wipe_in_progress"})
	atMarker := make([]any, writers)
	for i := range writers {
		atMarker[i] = b.stored(t, fmt.Sprintf("row%d", i))["sort_order"]
	}
	group.Wait()
	for i := range writers {
		if !errors.Is(last[i], docstore.ErrOwnerDeleting) {
			t.Errorf("writer %d stopped with %v, want ErrOwnerDeleting", i, last[i])
		}
		after := b.stored(t, fmt.Sprintf("row%d", i))["sort_order"]
		if after != atMarker[i] {
			t.Errorf("row%d: sort_order %v when the marker write returned, %v afterwards: a write committed behind the marker", i, atMarker[i], after)
		}
		if atMarker[i] == int64(0) {
			t.Errorf("row%d was never written before the marker: the race was not exercised", i)
		}
	}
}

// Python checks "is this item deleted or locked" before its write and outside any
// transaction (backend/routers/action_items.py:771-791). Go's update route makes the decision
// again inside the transaction that writes, so an update can never land on a row that a
// concurrent request already retired. The rename below goes through the route's handler.
func TestAnUpdateRacingARetirementNeverWritesOntoTheRetiredItem(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	const rows = 24
	for i := range rows {
		a.seed(t, fmt.Sprintf("row%02d", i), map[string]any{"description": "original", "completed": false})
	}
	retire := func(_ string, _ bool, current rules.Fields) (rules.Write, error) {
		// The retirement records the description it retired, in the same transaction.
		patch := rules.Fields{"deleted": true, "description_at_retirement": current["description"]}
		return rules.Write{Fields: patch, Changed: true}, nil
	}
	var group sync.WaitGroup
	renamed := make([]error, rows)
	for i := range rows {
		id := fmt.Sprintf("row%02d", i)
		group.Go(func() {
			for {
				_, err := a.store.Mutate(t.Context(), a.call, rules.MutationUpdate, []string{id}, actionitems.MutationOptions{}, retire)
				if !errors.Is(err, actionitemstore.ErrContention) {
					if err != nil {
						t.Errorf("retire %s: %v", id, err)
					}
					return
				}
			}
		})
		group.Go(func() {
			rename := item(id)
			rename.body = `{"description":"renamed"}`
			for {
				_, renamed[i] = a.do(t, a.call, "PATCH /v1/action-items/{action_item_id}", rename)
				if response, known := errors.AsType[*apix.Error](renamed[i]); !known || response.Status != 503 {
					return
				}
			}
		})
	}
	group.Wait()
	refused := 0
	for i := range rows {
		id := fmt.Sprintf("row%02d", i)
		got := a.stored(t, id)
		if got["deleted"] != true || got["description"] != got["description_at_retirement"] {
			t.Errorf("%s: description %q, but it was retired as %q: an update landed on a retired row", id, got["description"], got["description_at_retirement"])
		}
		response, known := errors.AsType[*apix.Error](renamed[i])
		switch {
		case known && response.Status == 404:
			refused++
			if got["description"] != "original" {
				t.Errorf("%s: the rename was answered 404 but the description is %q", id, got["description"])
			}
		case renamed[i] != nil:
			t.Errorf("rename %s: %v", id, renamed[i])
		case got["description"] != "renamed":
			t.Errorf("%s: the rename was accepted but the description is %q", id, got["description"])
		}
	}
	t.Logf("%d of %d renames lost the race and were answered 404", refused, rows)
}

// A completion and a delete of the same row, at once. Whichever order Firestore picks, the
// row ends up deleted, the delete succeeds, and the completion either committed first or is
// told the row is gone. It never fails with a store error and never recreates the row.
func TestCompleteRacingDeleteLeavesNoDocumentAndNoError(t *testing.T) {
	t.Parallel()
	b := open(t)
	const rows = 12
	for i := range rows {
		b.seed(t, fmt.Sprintf("row%02d", i), map[string]any{"completed": false})
	}
	complete := func(_ string, found bool, current rules.Fields) (rules.Write, error) {
		if rules.Admit(found, current) != rules.AccessAllowed {
			return rules.Write{}, errMissing
		}
		return rules.Update(current, rules.CompletionPatch(true, b.now), b.now), nil
	}
	var group sync.WaitGroup
	completed, deleted := make([]error, rows), make([]error, rows)
	for i := range rows {
		id := fmt.Sprintf("row%02d", i)
		group.Go(func() {
			for {
				_, completed[i] = b.store.Mutate(t.Context(), b.call, rules.MutationToggle, []string{id}, actionitems.MutationOptions{}, complete)
				if !errors.Is(completed[i], actionitemstore.ErrContention) {
					return
				}
			}
		})
		group.Go(func() {
			for {
				deleted[i] = b.store.Delete(t.Context(), b.call, rules.MutationDelete, []string{id}, nil)
				if !errors.Is(deleted[i], actionitemstore.ErrContention) {
					return
				}
			}
		})
	}
	group.Wait()
	for i := range rows {
		id := fmt.Sprintf("row%02d", i)
		if deleted[i] != nil {
			t.Errorf("delete %s: %v", id, deleted[i])
		}
		if completed[i] != nil && !errors.Is(completed[i], errMissing) {
			t.Errorf("complete %s: %v, want success or the not-found refusal", id, completed[i])
		}
		if b.stored(t, id) != nil {
			t.Errorf("%s still exists after its delete returned", id)
		}
	}
}
