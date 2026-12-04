package finalizationdocs

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type redriveProbe struct {
	*finalization.Service
	firstEpoch int64
	checkpoint json.RawMessage
}

func (p *redriveProbe) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	job := run.Job()
	if job.Token > p.firstEpoch {
		var compact bytes.Buffer
		if job.Step == finalization.StepNotes && json.Compact(&compact, job.Checkpoint) == nil &&
			bytes.Equal(compact.Bytes(), p.checkpoint) {
			return queue.Done()
		}
		return queue.Fail(finalization.CauseInvalid)
	}
	if err := run.Save(ctx, finalization.StepNotes, p.checkpoint); err != nil {
		return queue.FromError(err, finalization.CauseStore)
	}
	return queue.Fail(finalization.CauseStore)
}

func (*redriveProbe) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}

func TestFoldedRedrivePreservesPaidCheckpointAndRejectsReservedReceipt(t *testing.T) {
	store, bench, req := setup(t)
	store.SyncOnly = true
	store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, fields map[string]any, version time.Time) error {
		return tx.UpdateAtVersion(ref, fields, version)
	}
	req.Trigger, req.DispatchAvailable = rules.SyncUpdate, true
	put(t, bench, conversationPath, document{
		"status": "completed", "data_protection_level": "standard", "sync_content_revision": int64(4),
		pinAuthorityField: initialPinAuthority(), "finalization_engine": "pending", "finalization_owner_epoch": int64(1),
	})
	kind := finalization.Declaration()
	kind.Formats = append(kind.Formats, finalization.FoldedSyncFormat)
	policy := queuetest.Policy()
	policy.DeterministicMax = 1
	h := queuetest.Open(t, policy, kind)
	service := &finalization.Service{Queue: h.Store, Folded: store, Replay: store}
	intent, err := service.Admit(t.Context(), req)
	if err != nil || !intent.FoldedSync() {
		t.Fatalf("admit: %+v %v", intent, err)
	}
	checkpoint := json.RawMessage(`{"id":"stable-notes-operation"}`)
	h.Start(map[string]queue.Handler{finalization.Kind: &redriveProbe{service, 1, checkpoint}})
	parked := h.Settled(intent.JobID)
	if *parked.Outcome != queue.TerminalFailure || parked.Token != 1 {
		t.Fatalf("expected parked job: %+v", parked)
	}
	status, err := service.Status(t.Context(), req.Ref, intent.Revision)
	if err != nil || status.QueueEpoch != parked.Token || status.OwnerEpoch != intent.OwnerEpoch {
		t.Fatalf("status did not expose the recovery epochs: %+v %v", status, err)
	}
	source := read(t, bench, conversationPath)
	source["status"] = completed
	job := field[map[string]any](source, foldedCustodyField)
	job["status"], job[queueEpochField] = deadLetter, parked.Token
	job["go_sync_reference_operations"] = document{"op_fixture": "reserved"}
	put(t, bench, conversationPath, source)

	if err := service.RedriveFoldedSync(t.Context(), req.Ref, intent.Revision, intent.OwnerEpoch, parked.Token); !errors.Is(err, queue.ErrState) {
		t.Fatalf("reserved receipt allowed redrive: %v", err)
	}
	job["go_sync_reference_operations"] = document{"op_fixture": "settled"}
	put(t, bench, conversationPath, source)
	// Reopen Firestore first to model a crash before the SQL redrive.
	guard := queue.AdmittingForTest(t, req.Ref.Owner)
	if err := store.PrepareRedrive(t.Context(), guard, intent, parked.Token, parked.BudgetRequeues); err != nil {
		t.Fatalf("prepare redrive: %v", err)
	}
	if err := service.RedriveFoldedSync(t.Context(), req.Ref, intent.Revision, intent.OwnerEpoch, parked.Token-1); err == nil {
		t.Fatal("earlier queue epoch allowed redrive")
	}
	if err := service.RedriveFoldedSync(t.Context(), req.Ref, intent.Revision, intent.OwnerEpoch, parked.Token); err != nil {
		t.Fatalf("redrive: %v", err)
	}
	recovered := h.Until(intent.JobID, "recovery succeeds", func(job queue.Job) bool {
		return job.Token > parked.Token && job.Outcome != nil
	})
	if *recovered.Outcome != queue.TerminalSuccess || recovered.BudgetRequeues != parked.BudgetRequeues {
		t.Fatalf("checkpoint or lifetime budget changed: %+v", recovered)
	}
	row := read(t, bench, conversationPath)
	job = field[map[string]any](row, foldedCustodyField)
	if row["finalization_engine"] != "go" || job["dispatch_generation"] != int64(2) ||
		field[map[string]any](job, "go_sync_reference_operations")["op_fixture"] != "settled" {
		t.Fatalf("recovery changed owner or receipts: %v", row)
	}
}
