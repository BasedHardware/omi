package batchdocs_test

import (
	"context"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchdocs"
	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type lostReceipt struct {
	batchdocs.Results
	db         docstoretest.Bench
	firstWrite chan time.Time
}

func (w lostReceipt) Put(ctx context.Context, g queue.Guarded, req batchunit.Request, tr batchunit.Transcript) (batchunit.Receipt, error) {
	receipt, err := w.Results.Put(ctx, g, req, tr)
	if err != nil {
		return batchunit.Receipt{}, err
	}
	snap, err := w.db.Raw.Doc(receipt.Result).Get(ctx)
	if err != nil {
		return batchunit.Receipt{}, err
	}
	// Lose the response after Firestore committed but before the queue can checkpoint.
	select {
	case w.firstWrite <- snap.UpdateTime:
		return batchunit.Receipt{}, queue.Classify(context.DeadlineExceeded, queue.Retry(batchdocs.CauseStoreUnavailable, 0))
	default:
		return receipt, nil
	}
}

func TestRetryAfterFirestoreCommitBeforeReceipt(t *testing.T) {
	t.Parallel()
	db := docstoretest.Open(t)
	results, _ := adapter(db)
	h := queuetest.Open(t, queuetest.Policy(), batchunit.Declaration(batchdocs.Causes()...))
	writer := lostReceipt{Results: results, db: db, firstWrite: make(chan time.Time, 1)}
	speech := routeRecorder{calls: make(chan batchunit.Request, 4)}
	service := &batchunit.Service{
		Queue: h.Store, Speech: speech, Results: writer, Accounts: anyone{}, Observer: quiet{},
		Keys: func(owner, id string) string { return owner + "/" + id },
	}
	job, err := service.Admit(t.Context(), "owner", batchunit.Unit{
		ID: "u1", Source: batchunit.Source{Ref: "audio/u1"}, OrderAt: time.Unix(100, 0),
	})
	if err != nil {
		t.Fatal(err)
	}
	h.Start(map[string]queue.Handler{batchunit.Kind: service})
	done := h.Settled(job.Key)
	if *done.Outcome != queue.TerminalSuccess || done.Attempts != 2 || done.Step != batchunit.StepStored {
		t.Fatalf("retry did not settle: %+v", done)
	}
	op := queue.OperationID(job.Key, batchunit.StepSpeech)
	if len(speech.calls) != 2 || (<-speech.calls).Operation != op || (<-speech.calls).Operation != op {
		t.Fatal("expected two speech attempts with the same operation")
	}
	receipt, ok := batchunit.Stored(done.Checkpoint)
	if !ok || receipt.Operation != op || receipt.Result != "users/owner/batch_unit_results/u1" {
		t.Fatalf("unexpected checkpoint: %s", done.Checkpoint)
	}
	snap, err := db.Raw.Doc(receipt.Result).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if len(writer.firstWrite) != 1 || !snap.UpdateTime.Equal(<-writer.firstWrite) || snap.Data()["operation"] != op {
		t.Fatal("retry did not preserve the original Firestore result")
	}
}
