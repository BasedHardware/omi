package reviewstore_test

import (
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestCitationBatchAtReadLimit(t *testing.T) {
	b := openJournal(t)
	const prefix = "users/" + journalOwner + "/"
	b.seed(t, prefix+"memories/m", map[string]any{"id": "m"})
	b.seed(t, prefix+"conversations/c", map[string]any{"entity_ids": []any{"first", "second"}})
	b.seed(t, prefix+"people/root", map[string]any{"name": "Root"})
	ids := make([]any, 100)
	for i := range ids {
		ids[i] = fmt.Sprintf("gone%d", i)
	}
	for key, sources := range map[string][]any{"first": ids, "second": {"m"}} {
		b.seed(t, prefix+"knowledge_nodes/"+key, map[string]any{"node_type": "organization", "label": key, "memory_ids": sources})
		b.seed(t, prefix+"people/"+key, map[string]any{"name": key})
		b.seed(t, prefix+"knowledge_edges/"+key, map[string]any{"source_id": "person:root", "target_id": "person:" + key, "memory_ids": sources})
	}
	prepare := func(_ docstore.TenantReadTx, _, _ string, row map[string]any, _ int, _ time.Time, _ func(map[string]any) ([]any, error)) (map[string]any, int, error) {
		return row, 0, nil
	}
	call := apitest.CallForTest(t, journalOwner)
	for _, limit := range []int{260, 1536} {
		s := reviewstore.New(b.docs, clock.Fixed{T: b.now}, journalTestSecret(), nil).WithConversation(limit, 10*time.Second, prepare)
		wantPartial := limit == 260
		body, partial, err := s.EntityPage(t.Context(), call, "person:root", "", "")
		people, ok := body["people"].([]review.Entity)
		if err != nil || partial != wantPartial || !ok || len(people) != 1 || people[0].ID != "person:second" {
			t.Fatalf("limit=%d people=%v partial=%t err=%v", limit, people, partial, err)
		}
		chips, err := s.ConversationEntities(t.Context(), call, "c", "", "")
		if err != nil || chips.Truncated != wantPartial || len(chips.Entities) != 1 || chips.Entities[0].ID != "second" {
			t.Fatalf("limit=%d chips=%v err=%v", limit, chips, err)
		}
	}
}
