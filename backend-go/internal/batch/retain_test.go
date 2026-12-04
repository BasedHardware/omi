package batch

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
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

type retentionFixture struct {
	eraseFixture
	artifacts []Artifact
	cutoff    time.Time
}

func (f *retentionFixture) DueArtifacts(context.Context, queue.Guarded, Owner, int) ([]Artifact, error) {
	return f.artifacts, nil
}

func (f *retentionFixture) RecordDeleted(_ context.Context, _ queue.Guarded, _ []Artifact) error {
	f.trace = append(f.trace, "checkpoint")
	return nil
}

func (f *retentionFixture) PruneReceipts(_ context.Context, _ queue.Guarded, _ Owner, cutoff time.Time, _ int) (int, error) {
	f.trace = append(f.trace, "prune")
	f.cutoff = cutoff
	return 0, nil
}

func (f *retentionFixture) Delete(_ context.Context, _ queue.Guarded, _ Artifact) error {
	f.trace = append(f.trace, "delete")
	return f.deleteErr
}

func TestRetentionSeparatesArtifactCheckpointFromReceiptDeadline(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 3, 0, 0, 0, 0, time.UTC)
	owner := Owner{ID: "fixture", Epoch: 1}
	f := &retentionFixture{
		eraseFixture: eraseFixture{now: now, deleteErr: errors.New("fixture storage failure")},
		artifacts: []Artifact{{
			Key:    UnitKey{OwnerID: owner.ID, Epoch: owner.Epoch},
			Object: ObjectRef{Generation: 3}, CleanupAfter: now,
		}},
	}
	retention := Retention{Inventory: f, Objects: f, Receipts: f, Clock: f}
	guard := queue.GuardedForTest(t, owner.ID, "retention")
	if _, err := retention.retainPage(t.Context(), guard, owner); !errors.Is(err, f.deleteErr) {
		t.Fatalf("unexpected object failure: %v", err)
	}
	if got := strings.Join(f.trace, " "); got != "delete" {
		t.Fatalf("retention left its object checkpoint after a failed delete: %s", got)
	}
	f.trace, f.deleteErr = nil, nil
	if more, err := retention.retainPage(t.Context(), guard, owner); more || err != nil {
		t.Fatalf("single retention page returned more=%t, err=%v", more, err)
	}
	if got := strings.Join(f.trace, " "); got != "delete checkpoint prune" {
		t.Fatalf("wrong retention order: %s", got)
	}
	if !f.cutoff.Equal(now.Add(-45*24*time.Hour)) || ArtifactRetention != 24*time.Hour {
		t.Fatalf("unexpected retention window: %v", f.cutoff)
	}
}
