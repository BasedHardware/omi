package batch

import (
	"errors"
	"testing"
	"time"
)

func TestRetentionRejectsHeldFutureAndForeignArtifacts(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 3, 0, 0, 0, 0, time.UTC)
	owner := Owner{ID: "fixture", Epoch: 1}
	item := Artifact{
		Key: UnitKey{OwnerID: owner.ID, Epoch: owner.Epoch}, CleanupAfter: now, Object: ObjectRef{Generation: 1},
	}
	if err := checkRetentionPage(owner, now, []Artifact{item}); err != nil {
		t.Fatal(err)
	}
	cases := map[string]func(*Artifact){
		"held":     func(a *Artifact) { a.CleanupAfter = time.Time{} },
		"future":   func(a *Artifact) { a.CleanupAfter = now.Add(time.Second) },
		"foreign":  func(a *Artifact) { a.Key.OwnerID = "other" },
		"unpinned": func(a *Artifact) { a.Object.Generation = 0 },
	}
	for name, mutate := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			a := item
			mutate(&a)
			if err := checkRetentionPage(owner, now, []Artifact{a}); !errors.Is(err, ErrEraseInventory) {
				t.Fatalf("unexpected retention decision: %v", err)
			}
		})
	}
}
