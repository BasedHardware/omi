package reviewstore_test

import (
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestFencedReviewReads(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	const owner = "uid-test-review"
	root := "users/" + owner
	seed := func(path string, fields map[string]any) {
		t.Helper()
		if _, err := bench.Raw.Doc(path).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	seed(root+"/task_intelligence_control/state", map[string]any{"account_generation": 2, "workflow_mode": "read"})
	seed(root+"/workstreams/z", map[string]any{"title": "Last", "account_generation": 2})
	seed(root+"/workstreams/a", map[string]any{"title": "First", "account_generation": 2})
	seed(root+"/workstreams/b", map[string]any{"title": "Old"})
	seed(root+"/workstreams/c", map[string]any{"title": "Closed", "status": "cancelled", "account_generation": 2})
	seed("users/uid-test-other/workstreams/a", map[string]any{"title": "Different owner", "account_generation": 2})
	seed(root+"/open_loop_cards/2026-12-09", map[string]any{"data": []map[string]any{
		{"state": "pending", "id": "task-a", "question": "Confirm the test plan?"},
		{"state": "answered", "id": "task-b", "question": "Answered"},
	}})
	benchClock := clock.Fixed{T: time.Date(2026, 12, 11, 8, 0, 0, 0, time.UTC)}
	store := reviewstore.New(bench.Store, benchClock, "", nil)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: owner}})
	projects, err := store.Projects(t.Context(), call)
	want := []review.Entity{{ID: "a", Type: "project", Name: "First"}, {ID: "z", Type: "project", Name: "Last"}}
	if err != nil || !slices.Equal(projects, want) {
		t.Fatalf("projects = %+v, %v", projects, err)
	}
	cards, err := store.OpenLoops(t.Context(), call, time.UTC)
	if err != nil || len(cards) != 1 || cards[0].ID != "task-a" || cards[0].Date != "2026-12-09" {
		t.Fatalf("fallback cards = %+v, %v", cards, err)
	}
	seed(root+"/open_loop_cards/2026-12-10", map[string]any{"data": []any{}})
	cards, err = store.OpenLoops(t.Context(), call, time.UTC)
	if err != nil || cards == nil || len(cards) != 0 {
		t.Fatalf("completed empty day = %+v, %v", cards, err)
	}
	bench.Mark(t, owner, map[string]any{"wipe_status": "deleting"})
	if _, err := store.Projects(t.Context(), call); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("deletion fence = %v", err)
	}
}
