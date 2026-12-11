package stagedtaskstore_test

import (
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/stagedtaskstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestGenerationAndTenantScope(t *testing.T) {
	b := docstoretest.Open(t)
	s := stagedtaskstore.New(b.Store)
	ctx := t.Context()
	call := apitest.CallForTest(t, "usr-a")
	now := time.Unix(1000, 0).UTC()
	seed := map[string]map[string]any{
		"users/usr-a/task_intelligence_control/state": {"account_generation": 2},
		"users/usr-a/candidates/current":              {"candidate_id": "current", "account_generation": 2, "created_at": now, "status": "pending"},
		"users/usr-a/candidates/older":                {"candidate_id": "older", "account_generation": 1, "created_at": now, "status": "pending"},
		"users/usr-b/candidates/other":                {"candidate_id": "other", "account_generation": 2, "created_at": now, "status": "pending"},
		"users/usr-a/staged_tasks/a":                  {},
		"users/usr-a/staged_tasks/b":                  {"completed": true},
	}
	for path, row := range seed {
		if _, err := b.Raw.Doc(path).Set(ctx, row); err != nil {
			t.Fatal(err)
		}
	}
	page, err := s.Candidates(ctx, call, "pending", 1, 0)
	if err != nil || page.More || len(page.Rows) != 1 || page.Rows[0]["candidate_id"] != "current" {
		t.Fatalf("candidate page = %v, %v", page, err)
	}
	if row, readErr := s.Candidate(ctx, call, "older"); readErr != nil || row != nil {
		t.Fatalf("stale row = %v, %v", row, readErr)
	}
	generation, ids, err := s.Inventory(ctx, call, "a", 1)
	if err != nil || generation != 2 || !slices.Equal(ids, []string{"b"}) {
		t.Fatalf("inventory = %v, %v, %v", generation, ids, err)
	}
	b.Mark(t, "usr-a", map[string]any{"status": "pending"})
	if _, _, err := s.Projection(ctx, call); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("projection during deletion: %v", err)
	}
}
