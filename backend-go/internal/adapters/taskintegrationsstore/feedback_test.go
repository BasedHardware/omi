package taskintegrationsstore

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestFeedbackSendsOneCandidateRejection(t *testing.T) {
	t.Parallel()
	const owner, candidate, generation = "uid-test-1", "candidate-1", 2
	bench := docstoretest.Open(t)
	ctx := t.Context()
	_, err := bench.Raw.Doc("users/"+owner+"/task_intelligence_control/state").Set(ctx, map[string]any{
		"account_generation": generation,
	})
	if err != nil {
		t.Fatal(err)
	}
	call := apitest.CallForTest(t, owner)
	peer := &rejectionRecorder{}
	store := New(bench.Store, nil, peer, nil)
	now := time.Date(2026, time.December, 1, 12, 0, 0, 0, time.UTC)
	intervention, err := store.Intervene(ctx, call, taskintegrations.Mutation{
		Generation: generation, Key: "intervention-1", Now: now,
		Body: taskintegrations.Document{
			"surface": "suggested", "subject_kind": "candidate", "subject_id": candidate,
			"dedupe_key": "candidate-1", "expires_at": now.Add(time.Hour),
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	_, err = store.Feedback(ctx, call, taskintegrations.Mutation{
		Generation: generation, Key: "feedback-1", Now: now,
		Body: taskintegrations.Document{
			"subject_kind": "candidate", "subject_id": candidate, "intervention_id": intervention["intervention_id"],
			"action": "dismiss", "reason": "not_mine",
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	want := rejection{owner: owner, candidate: candidate, reason: "not_mine", generation: generation}
	if len(peer.received) != 1 || peer.received[0] != want {
		t.Fatalf("Candidate port received %v, want one rejection %v", peer.received, want)
	}
}

type rejection struct {
	owner, candidate, reason string
	generation               int64
}

type rejectionRecorder struct{ received []rejection }

func (r *rejectionRecorder) RejectPending(_ context.Context, call apix.Call, id, reason string, generation int64) error {
	r.received = append(r.received, rejection{owner: call.Tenant(), candidate: id, reason: reason, generation: generation})
	return nil
}

func (*rejectionRecorder) CompleteTask(context.Context, apix.Call, string, string, int64) (string, error) {
	return "", errors.New("unexpected task completion")
}
