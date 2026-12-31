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

func TestCheckpointAndArtifactReceipts(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	now := time.Date(2026, 12, 11, 12, 0, 0, 0, time.UTC)
	store := New(bench.Store, clock.Fixed{T: now}, nil)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	if _, err := bench.Raw.Doc("users/owner/workstreams/stream").Set(t.Context(), map[string]any{"latest_event_sequence": 0}); err != nil {
		t.Fatal(err)
	}
	mutation := workstreams.Mutation{WorkstreamID: "stream", Key: "first"}
	fields := workstreams.ArtifactProposal{
		LogicalKey: "plan", Version: 1, Kind: "document", URI: "https://example.test/plan",
		ContentHash: "0000000000000000", EventIDs: []string{}, Evidence: []workstreams.EvidenceRef{},
	}
	proposal := workstreams.ArtifactCreate{Mutation: mutation, ArtifactProposal: fields}
	artifact, err := store.CreateArtifact(t.Context(), call, proposal)
	if err != nil {
		t.Fatal(err)
	}
	for range 2 {
		reviewed, transitionErr := store.TransitionArtifact(t.Context(), call, workstreams.ArtifactTransition{
			Mutation: mutation, ArtifactID: artifact.ID, Status: "awaiting_review",
		})
		if transitionErr != nil || reviewed.Status != "awaiting_review" {
			t.Fatalf("transition: %v, %v", reviewed, transitionErr)
		}
	}
	initial, err := store.CreateArtifact(t.Context(), call, proposal)
	if err != nil || initial.Status != "draft" {
		t.Fatalf("creation replay changed: %v, %v", initial, err)
	}
	checkpointFields := workstreams.CheckpointProposal{
		RuntimeID: "runtime", Sequence: 2, Context: "Reviewed", Evidence: []workstreams.EvidenceRef{},
	}
	checkpoint := workstreams.CheckpointWrite{Mutation: mutation, CheckpointProposal: checkpointFields}
	for range 2 {
		result, checkpointErr := store.UpsertCheckpoint(t.Context(), call, checkpoint)
		if checkpointErr != nil || result.Sequence != 2 || result.UpdatedAt != now {
			t.Fatalf("checkpoint: %v, %v", result, checkpointErr)
		}
	}
	checkpoint.Key = "second"
	checkpoint.Sequence = 1
	if _, conflict := store.UpsertCheckpoint(t.Context(), call, checkpoint); !errors.Is(conflict, workstreams.ErrWorkflowConflict) {
		t.Fatalf("backward checkpoint: %v", conflict)
	}
}

func TestListCheckpointsSkipsExtraFields(t *testing.T) {
	bench := docstoretest.Open(t)
	now := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	store := New(bench.Store, clock.Fixed{T: now}, nil)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	fields := map[string]any{"runtime_id": "runtime", "last_event_sequence": 1, "context_summary": "fixture", "workstream_id": "stream", "updated_at": now}
	for _, id := range []string{"valid", "invalid"} {
		fields["checkpoint_id"] = id
		if id == "invalid" {
			fields["created_at"] = now
		}
		if _, err := bench.Raw.Doc("users/owner/workstreams/stream/continuation_checkpoints/"+id).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	rows, err := store.ListCheckpoints(t.Context(), call, "stream")
	if err != nil || len(rows) != 1 || rows[0].ID != "valid" {
		t.Fatalf("checkpoints: %+v, %v", rows, err)
	}
}

func TestArtifactStatusJournalUsesPathEvenWithStaleDescriptorIDs(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, clock.System{}, nil)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	root := "users/owner/workstreams/"
	for _, id := range []string{"target", "sibling"} {
		if _, err := b.Raw.Doc(root+id).Set(t.Context(), map[string]any{"latest_event_sequence": 0}); err != nil {
			t.Fatal(err)
		}
	}
	fields := workstreams.ArtifactProposal{LogicalKey: "plan", Version: 1, Kind: "document", URI: "https://example.test", ContentHash: "0000000000000000", EventIDs: []string{}, Evidence: []workstreams.EvidenceRef{}}
	row := workstreams.Artifact{ID: "old", WorkstreamID: "sibling", Status: "draft", CreatedAt: time.Now().UTC(), ArtifactProposal: fields}
	if _, err := b.Raw.Doc(root+"target/"+artifactCollection+"/current").Set(t.Context(), row); err != nil {
		t.Fatal(err)
	}
	mutation := workstreams.Mutation{Key: "k", WorkstreamID: "target"}
	_, err := store.TransitionArtifact(t.Context(), call, workstreams.ArtifactTransition{Mutation: mutation, ArtifactID: "current", Status: "awaiting_review"})
	if err != nil {
		t.Fatal(err)
	}
	for _, stream := range []string{"target", "sibling"} {
		events, err := store.ListEvents(t.Context(), call, workstreams.EventPage{WorkstreamID: stream, Limit: 100})
		if err != nil {
			t.Fatal(err)
		}
		if stream == "sibling" && len(events) != 0 {
			t.Fatal("journal written to sibling")
		}
		if stream == "target" && (len(events) != 1 || events[0].WorkstreamID != stream || events[0].ID != stableDocumentID("wse", "owner", stream, "artifact-status", "current", "awaiting_review")) {
			t.Fatalf("wrong journal: %+v", events)
		}
	}
}
