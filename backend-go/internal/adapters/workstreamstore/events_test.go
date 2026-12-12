package workstreamstore

import (
	"errors"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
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
