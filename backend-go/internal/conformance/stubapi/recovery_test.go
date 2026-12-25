package stubapi

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/conformance/kitstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestBatchRecoveryAfterResultBeforeReceipt(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	url := pgtest.New(t)
	open := func() *kitstore.Store {
		t.Helper()
		store, err := kitstore.Open(ctx, url)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(store.Close)
		return store
	}
	store := open()
	if err := store.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	const owner, unit = "synthetic-owner", "synthetic-unit"
	ref := BatchKey(owner, unit)
	g := queuetest.Guarded(t, owner, ref)
	req := batchunit.Request{Owner: owner, UnitID: unit, Operation: g.Operation(batchunit.StepSpeech)}
	a := queuetest.Admitting(t, owner)
	if paid, err := store.StageInput(ctx, a, ref, "original", req.Operation); err != nil || paid {
		t.Fatalf("initial admission: paid=%v err=%v", paid, err)
	}
	if _, err := (BatchSpeech{Inputs: store}).Recover(ctx, g, req); !errors.Is(err, batchunit.ErrNotCommitted) {
		t.Fatalf("input alone yielded recovery: %v", err)
	}
	// Lose the receipt after the result commits. A new worker has only Postgres.
	if _, err := (BatchResults{Store: store}).Put(ctx, g, req, batchunit.Transcript{Text: "committed"}); err != nil {
		t.Fatal(err)
	}
	restarted := open()
	retry := queuetest.Guarded(t, owner, ref)
	if paid, err := restarted.StageInput(ctx, a, ref, "replacement", req.Operation); err != nil || !paid {
		t.Fatalf("repeated admission: paid=%v err=%v", paid, err)
	}
	if input, err := restarted.Input(ctx, retry, ref); err != nil || input != "original" {
		t.Fatalf("replayed input: %q err=%v", input, err)
	}
	receipt, err := (BatchResults{Store: restarted}).Put(ctx, retry, req, batchunit.Transcript{Text: "duplicate"})
	if err != nil || receipt.Result != ref || receipt.Operation != req.Operation {
		t.Fatalf("replayed receipt: %+v err=%v", receipt, err)
	}
	speech := BatchSpeech{Inputs: restarted}
	if got, err := speech.Recover(ctx, retry, req); err != nil || got.Text != "committed" {
		t.Fatalf("recovery: %+v err=%v", got, err)
	}
	req.Operation = "different-operation"
	if _, err := speech.Recover(ctx, retry, req); !errors.Is(err, batchunit.ErrNotCommitted) {
		t.Fatalf("other operation reused a result: %v", err)
	}
}
