package batchconv

import (
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestDiscoveryFindsClosestThroughOwnerScopedTxScan(t *testing.T) {
	t.Parallel()
	b := fixture(t)
	at := func(s int64) time.Time { return time.Unix(s, 0).UTC() }
	b.put(t, "users/"+testOwner+"/conversations/near", map[string]any{"id": "near", "started_at": at(95), "finished_at": at(112), "created_at": at(200)})
	b.put(t, "users/"+testOwner+"/conversations/outside", map[string]any{"id": "outside", "started_at": at(500), "finished_at": at(600), "created_at": at(700)})
	b.put(t, "users/other-owner/conversations/near", map[string]any{"id": "near", "started_at": at(95), "finished_at": at(112), "created_at": at(900)})
	g := queue.GuardedForTest(t, testOwner, "assign")
	query := batch.CandidateQuery{Authority: b.id.Authority, Part: batch.ProjectionPartInput{CaptureAt: 100, AudioEnd: 110}}
	got, err := b.store.FindCandidates(t.Context(), g, query)
	if err != nil || !slices.Equal(got.CandidateIDs, []string{"near"}) {
		t.Fatalf("candidates = %v, %v; want [near] from the owner's own conversations", got.CandidateIDs, err)
	}
}
