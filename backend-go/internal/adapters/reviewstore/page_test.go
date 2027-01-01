package reviewstore_test

import (
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestPageOfferCommitsBeforeEdges(t *testing.T) {
	b := openJournal(t)
	const prefix = "users/" + journalOwner + "/"
	b.seed(t, prefix+"people/a", map[string]any{"name": "Anne"})
	b.seed(t, prefix+"people/b", map[string]any{"name": "Ann"})
	b.seed(t, prefix+"knowledge_edges/e", map[string]any{"source_id": "person:a", "target_id": "person:b"})
	b.seed(t, prefix+"review_proposals/q", identityProposal(b.now))
	var committed atomic.Bool
	// The last people read resolves the edge to person:b.
	b.after["users/people"] = func() { committed.Store(b.writes.Load() == 1) }
	s := reviewstore.New(b.docs, clock.Fixed{T: b.now}, journalTestSecret(), nil).WithConversation(1536, 10*time.Second, nil)
	body, partial, err := s.EntityPage(t.Context(), apitest.CallForTest(t, journalOwner), "person:a", "", "")
	if err != nil || partial || body["pending_question"] == nil || !committed.Load() {
		t.Fatalf("committed before edges=%t, writes=%d, partial=%t, err=%v", committed.Load(), b.writes.Load(), partial, err)
	}
}

func identityProposal(now time.Time) map[string]any {
	person := func(id string) map[string]any {
		return map[string]any{"name": id, "entity_id": "person:" + id, "type": "person"}
	}
	return map[string]any{
		"status": "pending", "created_at": now, "evidence_version": "v1",
		"item": map[string]any{
			"kind": "same_person", "item_id": "same_person:one", "title": "Same?", "created_at": now,
			"same_person": map[string]any{"left": person("a"), "right": person("b"), "reason": "Alias"},
		},
	}
}

func TestPageRequiresExplicitDreamPolicy(t *testing.T) {
	b := openJournal(t)
	const prefix = "users/" + journalOwner + "/"
	b.seed(t, "users/"+journalOwner, map[string]any{"plan": "free"})
	b.seed(t, prefix+"people/a", map[string]any{"name": "Anne"})
	proposal := identityProposal(b.now)
	proposal["dream_origin"] = true
	b.seed(t, prefix+"review_proposals/q", proposal)
	s := reviewstore.New(b.docs, clock.Fixed{T: b.now}, journalTestSecret(), nil).WithConversation(1536, 10*time.Second, nil)
	s.WithAudience(func(string) string { return "" }, 100)
	body, partial, err := s.EntityPage(t.Context(), apitest.CallForTest(t, journalOwner), "person:a", "", "")
	if err != nil || partial || body["pending_question"] != nil || b.writes.Load() != 0 {
		t.Fatalf("missing policy: writes=%d, partial=%t, err=%v", b.writes.Load(), partial, err)
	}
}

func TestOrganizationRequiresLiveSupport(t *testing.T) {
	b := openJournal(t)
	const prefix = "users/" + journalOwner + "/"
	b.seed(t, prefix+"knowledge_nodes/org", map[string]any{"id": "org", "node_type": "organization", "label": "Team", "memory_ids": []any{"m"}})
	b.seed(t, prefix+"memories/m", map[string]any{"id": "m"})
	s := reviewstore.New(b.docs, clock.Fixed{T: b.now}, journalTestSecret(), nil).WithConversation(1536, 10*time.Second, nil)
	call := apitest.CallForTest(t, journalOwner)
	if body, _, err := s.EntityPage(t.Context(), call, "org", "", ""); err != nil || body["name"] != "Team" {
		t.Fatalf("page=%v err=%v", body, err)
	}
	b.seed(t, prefix+"memory_historical_overrides/m", map[string]any{"status": "tombstoned"})
	if body, _, err := s.EntityPage(t.Context(), call, "org", "", ""); err == nil || body != nil {
		t.Fatalf("page=%v err=%v", body, err)
	}
}

func TestPageRelationRequiresSupport(t *testing.T) {
	b := openJournal(t)
	const prefix = "users/" + journalOwner + "/"
	b.seed(t, prefix+"people/a", map[string]any{"name": "Anne"})
	b.seed(t, prefix+"people/b", map[string]any{"name": "Ann"})
	b.seed(t, prefix+"knowledge_edges/e", map[string]any{"source_id": "person:a", "target_id": "person:b", "memory_ids": []any{"m"}})
	b.seed(t, prefix+"memories/m", map[string]any{"id": "m"})
	s := reviewstore.New(b.docs, clock.Fixed{T: b.now}, journalTestSecret(), nil).WithConversation(1536, 10*time.Second, nil)
	for _, want := range []int{1, 0} {
		body, partial, err := s.EntityPage(t.Context(), apitest.CallForTest(t, journalOwner), "person:a", "", "")
		people, ok := body["people"].([]review.Entity)
		if err != nil || partial || !ok || len(people) != want {
			t.Fatalf("body=%v partial=%t err=%v", body, partial, err)
		}
		b.seed(t, prefix+"memory_historical_overrides/m", map[string]any{"status": "tombstoned"})
	}
}
