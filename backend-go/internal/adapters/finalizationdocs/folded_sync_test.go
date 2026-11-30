package finalizationdocs

import (
	"errors"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestFoldedSyncSQLStageSurvivesLostAckWithoutTransferringCustody(t *testing.T) {
	store, bench, req := setup(t)
	store.SyncOnly = true
	var leaseAttempts atomic.Int64
	store.ObserveFoldedAttempts = func(phase string, attempts int) {
		if phase == "lease" {
			leaseAttempts.Add(int64(attempts))
		}
	}
	kind := finalization.Declaration()
	kind.Formats = append(kind.Formats, finalization.FoldedSyncFormat)
	policy := queuetest.Policy()
	h := queuetest.Open(t, policy, kind)
	service := finalization.Service{Queue: h.Store, Lifecycle: store}
	intent := finalization.Intent{
		Ref: req.Ref, JobID: finalization.JobID(req.Ref, 1), Revision: 1,
		Trigger: rules.SyncUpdate, OwnerEpoch: 2,
	}
	staged, err := service.StageFoldedSync(t.Context(), intent)
	if err != nil || !staged.Initializing || staged.Format != finalization.FoldedSyncFormat {
		t.Fatalf("stage = %+v, %v", staged, err)
	}
	repeated, err := service.StageFoldedSync(t.Context(), intent)
	if err != nil || staged.Key != repeated.Key || !staged.CreatedAt.Equal(repeated.CreatedAt) {
		t.Fatalf("stage retry = %+v, %v", repeated, err)
	}
	claim := finalization.Claim{Intent: intent, Epoch: 1}
	guard := queue.GuardedForTest(t, req.Ref.Owner, intent.JobID)
	// No bind reached Firestore. A worker cannot acquire custody or create it.
	if _, _, err := store.BeginSync(t.Context(), guard, claim); !errors.Is(err, finalization.ErrFoldedUnbound) {
		t.Fatalf("unbound begin = %v", err)
	}
	if row := read(t, bench, conversationPath); row["finalization_engine"] != nil || row[foldedCustodyField] != nil {
		t.Fatalf("unbound admission set custody: %v", row)
	}
	if attempts := leaseAttempts.Load(); attempts != 1 {
		t.Fatalf("lease attempts = %d", attempts)
	}
	h.Start(map[string]queue.Handler{finalization.Kind: &service})
	dropped := h.Settled(intent.JobID)
	if *dropped.Outcome != queue.TerminalFenced || dropped.Attempts != policy.MaxAttempts || dropped.BudgetRequeues != 0 {
		t.Fatalf("unbound job did not stop at its retry cap: %+v", dropped)
	}
	if _, err := service.StageFoldedSync(t.Context(), intent); !errors.Is(err, queue.ErrState) {
		t.Fatalf("stage after expiry = %v", err)
	}
	if row := read(t, bench, conversationPath); row["finalization_engine"] != nil || row[foldedCustodyField] != nil {
		t.Fatalf("worker set custody without a bind: %v", row)
	}
}

func TestFoldedSyncLeaseRequiresMatchingGenerationAndBothDeletionGuards(t *testing.T) {
	store, bench, req := setup(t)
	store.SyncOnly = true
	intent := finalization.Intent{
		Ref: req.Ref, JobID: finalization.JobID(req.Ref, 1), Revision: 1,
		Trigger: rules.SyncUpdate, OwnerEpoch: 2,
	}
	job := document{
		"generation": foldedGeneration, "job_id": intent.JobID,
		"uid": req.Ref.Owner, "conversation_id": req.Ref.ID,
		"finalization_engine": "go", "finalization_owner_epoch": int64(2), "finalization_revision": int64(1),
		"processing_trigger": string(rules.SyncUpdate), "status": queued,
	}
	put(t, bench, conversationPath, document{
		"status": "processing", "finalization_engine": "go", "finalization_owner_epoch": int64(2),
		"finalization_job_id": intent.JobID, "finalization_revision": int64(1), foldedCustodyField: job,
	})
	guard := queue.GuardedForTest(t, req.Ref.Owner, intent.JobID)
	claim := finalization.Claim{Intent: intent, Epoch: 1}
	wrong := claim
	wrong.Intent.OwnerEpoch++
	if _, _, err := store.BeginSync(t.Context(), guard, wrong); !errors.Is(err, finalization.ErrStale) {
		t.Fatalf("wrong epoch = %v", err)
	}
	legacy := claim
	legacy.Intent.OwnerEpoch = 0
	put(t, bench, jobs+"/"+intent.JobID, job)
	if _, _, err := store.BeginSync(t.Context(), guard, legacy); !errors.Is(err, finalization.ErrStale) {
		t.Fatalf("legacy fallback = %v", err)
	}
	if _, _, err := store.BeginSync(t.Context(), guard, claim); err != nil {
		t.Fatalf("begin = %v", err)
	}
	source := read(t, bench, conversationPath)
	custody := field[map[string]any](source, foldedCustodyField)
	if source["status"] != "processing" || custody["status"] != leased ||
		custody[queueEpochField] != int64(1) || read(t, bench, jobs+"/"+intent.JobID)["status"] != queued {
		t.Fatalf("lease changed the wrong fields: %v", source)
	}
	put(t, bench, "users/"+req.Ref.Owner+"/deleted_conversations/"+req.Ref.ID, document{"deleted": true})
	if _, _, err := store.BeginSync(t.Context(), guard, claim); !errors.Is(err, finalization.ErrFoldedUnbound) {
		t.Fatalf("conversation tombstone = %v", err)
	}
	bench.Mark(t, req.Ref.Owner, document{"wipe_status": "running"})
	if _, _, err := store.BeginSync(t.Context(), guard, claim); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("account deletion marker = %v", err)
	}
}
