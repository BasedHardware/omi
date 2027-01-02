package messaging_test

import (
	"bytes"
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/messagingstore"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type failAfterProofPage struct{ messagingstore.Store }

func (s failAfterProofPage) Candidates(ctx context.Context, g queue.Guarded, q messagingmaint.Query) ([]messagingmaint.Candidate, error) {
	// The first page kept a and committed the deletion of b. The retry resumes at
	// their shared expiry with a removal budget of one, steps over a without
	// counting it again, and so next asks for the rows after a.
	if q.Pass == messagingmaint.PassProofs && q.After.Path == "channel_link_proofs/b" {
		return nil, queue.Classify(errors.New("interrupted page read"), queue.Retry(messagingstore.CauseUnavailable, 0))
	}
	return s.Store.Candidates(ctx, g, q)
}

func TestRetryAfterProofPageAtTiedExpiry(t *testing.T) {
	t.Parallel()
	docs := docstoretest.Open(t)
	h := queuetest.Open(t, queuetest.Policy(), messagingmaint.Declaration(messagingstore.Causes()...))
	ctx := t.Context()
	now := time.Date(2026, 12, 10, 21, 17, 0, 0, time.UTC)
	const proofs = "channel_link_proofs/"
	const mirrors = "users/synthetic/" + proofs
	if _, err := docs.Raw.Doc(proofs+"a").Set(ctx, map[string]any{"expires_at": now}); err != nil {
		t.Fatal(err)
	}
	for _, id := range []string{"b", "c", "d"} {
		for _, prefix := range []string{proofs, mirrors} {
			if _, err := docs.Raw.Doc(prefix+id).Set(ctx, map[string]any{"uid": "synthetic", "expires_at": now}); err != nil {
				t.Fatal(err)
			}
		}
	}
	budget, err := rules.NewBudget(2, 5)
	if err != nil {
		t.Fatal(err)
	}
	store := failAfterProofPage{messagingstore.Store{Docs: docs.Store}}
	service, err := messagingmaint.New(h.Store, store, clock.Fixed{T: now}, messagingmaint.Config{Budget: budget})
	if err != nil {
		t.Fatal(err)
	}
	tick := messagingmaint.TickAt(now)
	job, err := service.Admit(ctx, tick)
	if err != nil {
		t.Fatal(err)
	}
	h.Start(map[string]queue.Handler{messagingmaint.Kind: service})
	done := h.Settled(job.Key)
	receipt, ok := messagingmaint.Stored(done.Checkpoint)
	tally := receipt.Passes[messagingmaint.PassProofs]
	if !ok || done.Outcome == nil || *done.Outcome != queue.TerminalSuccess || receipt.Attempts != 2 ||
		tally.Removed != 2 || tally.Examined != 3 || tally.Kept[messagingmaint.KeptMalformed] != 1 {
		t.Fatalf("step %s reason %v receipt %+v", done.Step, done.Reason, receipt)
	}
	replay, err := service.Admit(ctx, tick)
	if err != nil || replay.Key != done.Key || replay.Token != done.Token || !bytes.Equal(replay.Checkpoint, done.Checkpoint) {
		t.Fatalf("replayed tick changed settled job: %+v, %v", replay, err)
	}
	for _, path := range []string{proofs + "a", proofs + "d", mirrors + "d"} {
		if !docs.Exists(t, path) {
			t.Errorf("lost %s", path)
		}
	}
	for _, path := range []string{proofs + "b", mirrors + "b", proofs + "c", mirrors + "c"} {
		if docs.Exists(t, path) {
			t.Errorf("left %s", path)
		}
	}
}
