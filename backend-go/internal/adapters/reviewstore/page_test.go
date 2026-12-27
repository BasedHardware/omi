package reviewstore_test

import (
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestPageOfferCommitsBeforeEdges(t *testing.T) {
	b := openJournal(t)
	const prefix = "users/" + journalOwner + "/"
	b.seed(t, prefix+"people/a", map[string]any{"name": "Anne"})
	b.seed(t, prefix+"people/b", map[string]any{"name": "Ann"})
	b.seed(t, prefix+"knowledge_edges/e", map[string]any{"source_id": "person:a", "target_id": "person:b"})
	person := func(id string) map[string]any {
		return map[string]any{"name": id, "entity_id": "person:" + id, "type": "person"}
	}
	b.seed(t, prefix+"review_proposals/q", map[string]any{
		"status": "pending", "created_at": b.now, "evidence_version": "v1",
		"item": map[string]any{
			"kind": "same_person", "item_id": "same_person:one", "title": "Same?", "created_at": b.now,
			"same_person": map[string]any{"left": person("a"), "right": person("b"), "reason": "Alias"},
		},
	})
	var committed atomic.Bool
	// The last people read resolves the edge to person:b.
	b.after["users/people"] = func() { committed.Store(b.writes.Load() == 1) }
	s := reviewstore.New(b.docs, clock.Fixed{T: b.now}, journalTestSecret(), nil).WithConversation(1536, 10*time.Second, nil)
	body, partial, err := s.EntityPage(t.Context(), apitest.CallForTest(t, journalOwner), "person:a", "", "")
	if err != nil || partial || body["pending_question"] == nil || !committed.Load() {
		t.Fatalf("committed before edges=%t, writes=%d, partial=%t, err=%v", committed.Load(), b.writes.Load(), partial, err)
	}
}
