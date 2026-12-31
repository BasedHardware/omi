package workstreamstore

import (
	"errors"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestJournalReplayAndConcurrentSequence(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	s := New(bench.Store, clock.System{}, nil)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	parent := bench.Raw.Doc("users/owner/workstreams/stream")
	if _, err := parent.Set(t.Context(), map[string]any{"latest_event_sequence": 0}); err != nil {
		t.Fatal(err)
	}
	proposal := workstreams.EventProposal{
		Kind: "user_note", Summary: "First", Sensitivity: "normal", Evidence: []workstreams.EvidenceRef{},
	}
	first := workstreams.EventAppend{WorkstreamID: "stream", Key: "first", Proposal: proposal}
	second := first
	second.Key = "second"
	second.Proposal.Summary = "Second"
	var writes sync.WaitGroup
	for _, input := range []workstreams.EventAppend{first, first, second} {
		writes.Go(func() {
			event, err := s.AppendEvent(t.Context(), call, input)
			if err != nil || event.ID == "" {
				t.Errorf("append: %v, %v", event, err)
			}
		})
	}
	writes.Wait()
	rows, err := s.ListEvents(t.Context(), call, workstreams.EventPage{WorkstreamID: "stream", Limit: 100})
	if err != nil || len(rows) != 2 || rows[0].Sequence != 1 || rows[1].Sequence != 2 {
		t.Fatalf("list: %v, %v", rows, err)
	}
	first.Proposal.Summary = "Changed"
	if _, conflict := s.AppendEvent(t.Context(), call, first); !errors.Is(conflict, workstreams.ErrWorkflowConflict) {
		t.Fatalf("changed replay: %v", conflict)
	}
	first.Generation++
	if _, conflict := s.AppendEvent(t.Context(), call, first); !errors.Is(conflict, workstreams.ErrWorkflowConflict) {
		t.Fatalf("stale generation: %v", conflict)
	}
}

func TestJournalWorkflowControl(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := New(b.Store, clock.System{}, nil)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	state := b.Raw.Doc("users/owner/task_intelligence_control/state")
	if _, err := b.Raw.Doc("users/owner/workstreams/stream").Set(t.Context(), map[string]any{"account_generation": 0}); err != nil {
		t.Fatal(err)
	}
	in := workstreams.EventAppend{WorkstreamID: "stream", Key: "event", Proposal: workstreams.EventProposal{Kind: "user_note", Summary: "Test", Sensitivity: "normal"}}
	for _, row := range []map[string]any{
		{"workflow_mode": "invalid"}, {"workflow_mode": []string{"read"}}, {"account_generation": -1},
		{"account_generation": "0"}, {"unknown": true},
	} {
		if _, err := state.Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
		var malformed *WorkflowControlError
		if _, err := s.AppendEvent(t.Context(), call, in); !errors.As(err, &malformed) || !errors.Is(err, workstreams.ErrWorkflowConflict) {
			t.Fatalf("%v: %v", row, err)
		}
	}
	if _, err := state.Set(t.Context(), map[string]any{"workflow_mode": "read"}); err != nil {
		t.Fatal(err)
	}
	if event, err := s.AppendEvent(t.Context(), call, in); err != nil || event.Sequence != 1 {
		t.Fatalf("read mode: %v, %v", event, err)
	}
}

func TestEventVisibilityAfterLimit(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := New(b.Store, clock.System{}, nil)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	now := time.Date(2026, 12, 31, 0, 0, 0, 0, time.UTC)
	for path, data := range map[string]map[string]any{
		"workstreams/s":                {"workstream_id": "s", "title": "S", "objective": "Obj", "status": "active", "latest_event_sequence": 0, "created_at": now, "updated_at": now},
		"deleted_conversations/gone":   {"deleted": true},
		"deleted_conversations/merged": {"sync_merged_into": "live"},
	} {
		if _, err := b.Raw.Doc("users/owner/"+path).Set(t.Context(), data); err != nil {
			t.Fatal(err)
		}
	}
	for _, id := range []string{"gone", "merged", "live"} {
		_, err := s.AppendEvent(t.Context(), call, workstreams.EventAppend{WorkstreamID: "s", Key: id, Proposal: workstreams.EventProposal{Kind: "conversation", Summary: id, Sensitivity: "normal", Evidence: []workstreams.EvidenceRef{{Kind: "conversation", ID: id, Scope: "canonical", SegmentIDs: []string{}}}}})
		if err != nil {
			t.Fatal(err)
		}
	}
	for limit := 1; limit <= 3; limit++ {
		rows, err := s.ListEvents(t.Context(), call, workstreams.EventPage{WorkstreamID: "s", Limit: limit})
		if err != nil || rows == nil || len(rows) != limit-1 || limit > 1 && rows[0].Summary != "merged" {
			t.Fatalf("limit %d: %v %v", limit, rows, err)
		}
	}
	detail, err := s.Detail(func(docstore.TenantReadTx, string) ([]map[string]any, error) { return nil, nil })(t.Context(), call, "s")
	if err != nil || len(detail.Events) != 2 || detail.Events[0].Summary != "merged" || detail.Events[1].Summary != "live" {
		t.Fatalf("detail events should hide removed source: %+v %v", detail.Events, err)
	}
}
