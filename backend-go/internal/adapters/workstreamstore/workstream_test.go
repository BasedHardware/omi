package workstreamstore

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestWorkstreamPatchReplaysOriginalSnapshot(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	now := time.Date(2026, 12, 11, 12, 0, 0, 0, time.UTC)
	store := New(bench.Store, clock.Fixed{T: now}, nil)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	fields := map[string]any{
		"workstream_id": "thread", "title": "Original", "objective": "Test the receipt",
		"status": "open", "created_at": now, "updated_at": now,
	}
	if _, err := bench.Raw.Doc("users/owner/workstreams/thread").Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
	original := map[string]any{"title": "First", "next_review_at": nil}
	mutation := workstreams.Mutation{WorkstreamID: "thread", Key: "key"}
	patch := workstreams.WorkstreamPatch{
		Mutation: mutation,
		Fields:   original, HashFields: original,
	}
	if row, err := store.PatchWorkstream(t.Context(), call, patch); err != nil || row.Title != "First" {
		t.Fatalf("patch: %v, %v", row, err)
	}
	other := patch
	other.Key = "another"
	other.Fields = map[string]any{"title": "Second"}
	other.HashFields = other.Fields
	if _, err := store.PatchWorkstream(t.Context(), call, other); err != nil {
		t.Fatal(err)
	}
	if row, err := store.PatchWorkstream(t.Context(), call, patch); err != nil || row.Title != "First" || row.NextReview != nil {
		t.Fatalf("replay: %v, %v", row, err)
	}
	other.Key = "key"
	if _, err := store.PatchWorkstream(t.Context(), call, other); !errors.Is(err, workstreams.ErrWorkflowConflict) {
		t.Fatalf("changed replay: %v", err)
	}
}
