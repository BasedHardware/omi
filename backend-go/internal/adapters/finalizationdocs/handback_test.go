package finalizationdocs

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestCompletedHandbackSealsEpochAndKeepsReceipts(t *testing.T) {
	store, bench, req := setup(t)
	store.SyncOnly = true
	store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, fields map[string]any) error {
		return tx.Update(ref, fields)
	}
	req.Trigger, req.DispatchAvailable = rules.SyncUpdate, true
	put(t, bench, conversationPath, document{
		"status": "completed", "data_protection_level": "standard", "sync_content_revision": int64(4),
		"finalization_engine": "pending", "finalization_owner_epoch": int64(1),
	})
	kind := finalization.Declaration()
	kind.Formats = append(kind.Formats, finalization.FoldedSyncFormat)
	h := queuetest.Open(t, queuetest.Policy(), kind)
	service := &finalization.Service{Queue: h.Store, Lifecycle: store, Folded: store, Handback: store}
	req.PendingOwnerEpoch = 2
	if _, err := service.Admit(t.Context(), req); !errors.Is(err, finalization.ErrStale) {
		t.Fatalf("outdated owner event: %v", err)
	}
	req.PendingOwnerEpoch, req.ExpectedSourceRevision = 1, 3
	if _, err := service.Admit(t.Context(), req); !errors.Is(err, finalization.ErrSourceChanged) {
		t.Fatalf("outdated source event: %v", err)
	}
	req.ExpectedSourceRevision = 4
	intent, err := service.Admit(t.Context(), req)
	if err != nil || !intent.FoldedSync() {
		t.Fatalf("admit: %+v %v", intent, err)
	}
	handback := func() error {
		return service.HandbackCompletedSync(t.Context(), req.Ref, intent.Revision, intent.OwnerEpoch)
	}
	if err := handback(); !errors.Is(err, queue.ErrState) {
		t.Fatalf("handback before SQL completion: %v", err)
	}
	source := read(t, bench, conversationPath)
	source["status"] = completed
	job := field[map[string]any](source, foldedCustodyField)
	job["status"], job["fanout_status"], job["go_fanout_sync_revision"] = completed, completed, int64(4)
	job["go_sync_reference_operations"] = document{"op_fixture": "reserved"}
	put(t, bench, conversationPath, source)
	h.Start(map[string]queue.Handler{finalization.Kind: initializeOnly{service}})
	if job := h.Settled(intent.JobID); *job.Outcome != queue.TerminalSuccess {
		t.Fatalf("SQL completion: %+v", job)
	}
	if err := handback(); !errors.Is(err, queue.ErrState) {
		t.Fatalf("handback with reserved receipt: %v", err)
	}
	job["go_sync_reference_operations"] = document{"op_fixture": "settled"}
	put(t, bench, conversationPath, source)
	for range 2 {
		if err := handback(); err != nil {
			t.Fatalf("handback: %v", err)
		}
	}
	row := read(t, bench, conversationPath)
	custody := field[map[string]any](row, foldedCustodyField)
	if row["finalization_engine"] != "python" || row["finalization_owner_epoch"] != int64(3) ||
		custody[handbackRevision] != int64(4) || field[map[string]any](custody, "go_sync_reference_operations")["op_fixture"] != "settled" {
		t.Fatalf("unexpected handback state: %v", row)
	}
	guard := queue.GuardedForTest(t, req.Ref.Owner, intent.JobID)
	if _, _, err := store.BeginSync(t.Context(), guard, finalization.Claim{Intent: intent, Epoch: 1}); !errors.Is(err, finalization.ErrStale) {
		t.Fatalf("old claimant after handback: %v", err)
	}
	bench.Mark(t, req.Ref.Owner, document{"wipe_status": "running"})
	if err := handback(); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("deletion must win over repeated handback: %v", err)
	}
}
