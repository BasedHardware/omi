package finalizationdocs

import (
	"context"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestInterruptedHandbackRequiresCommittedV2Receipt(t *testing.T) {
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
	h := queuetest.Open(t, queuetest.Policy(), kind)
	confirmed, lookups := false, 0
	var receipt finalization.NotesReceipt
	service := &finalization.Service{
		Queue: h.Store, Folded: store, Replay: store, InterruptedHandback: store,
		ConfirmNotesReceipt: func(_ context.Context, admission queue.Admitting, got finalization.NotesReceipt) error {
			lookups++
			if admission.Err() != nil || admission.Tenant() != req.Ref.Owner || got != receipt {
				t.Fatalf("unexpected receipt scope or identity: %v", got)
			}
			if !confirmed {
				return finalization.ErrCompletionAbsent
			}
			return nil
		},
	}
	intent, err := service.Admit(t.Context(), req)
	if err != nil {
		t.Fatalf("admit: %v", err)
	}
	receipt = finalization.NotesReceipt{
		JobID: intent.JobID, InputRevision: 4, OperationID: finalization.NotesV2OperationID(intent.JobID, 4),
	}
	handback := func(queueEpoch int64) error {
		return service.HandbackInterruptedSync(t.Context(), req.Ref, intent.Revision, intent.OwnerEpoch, queueEpoch)
	}
	if err := handback(1); !errors.Is(err, queue.ErrState) {
		t.Fatalf("handback before park: %v", err)
	}
	checkpoint := fmt.Appendf(nil, `{"id":%q,"input_hash":"submitted-hash","protocol":2,"step":"notes","sync_revision":4}`, receipt.OperationID)
	h.Start(map[string]queue.Handler{finalization.Kind: &redriveProbe{service, 1, checkpoint}})
	parked := h.Settled(intent.JobID)
	source := read(t, bench, conversationPath)
	source["sync_content_revision"] = int64(5)
	job := field[map[string]any](source, foldedCustodyField)
	job["status"], job[queueEpochField] = deadLetter, parked.Token
	job["go_sync_reference_operations"] = document{"op_fixture": "reserved"}
	put(t, bench, conversationPath, source)
	if err := handback(parked.Token); !errors.Is(err, queue.ErrState) || lookups != 0 {
		t.Fatalf("reserved side effect: %v, lookups=%d", err, lookups)
	}
	job["go_sync_reference_operations"] = document{"op_fixture": "settled"}
	source["go_sync_inline_fanout_revision"] = receipt.InputRevision
	put(t, bench, conversationPath, source)
	if err := handback(parked.Token); !errors.Is(err, queue.ErrState) || lookups != 0 {
		t.Fatalf("inline fanout already staged: %v, lookups=%d", err, lookups)
	}
	delete(source, "go_sync_inline_fanout_revision")
	put(t, bench, conversationPath, source)
	if err := handback(parked.Token + 1); !errors.Is(err, queue.ErrState) || lookups != 0 {
		t.Fatalf("stale queue epoch: %v, lookups=%d", err, lookups)
	}
	if err := handback(parked.Token); !errors.Is(err, finalization.ErrCompletionAbsent) {
		t.Fatalf("absent receipt: %v", err)
	}
	if row := read(t, bench, conversationPath); row["finalization_engine"] != "go" {
		t.Fatalf("absent receipt changed custody: %v", row)
	}
	confirmed = true
	if err := handback(parked.Token); err != nil {
		t.Fatalf("handback: %v", err)
	}
	confirmed = false
	if err := handback(parked.Token); err != nil || lookups != 2 {
		t.Fatalf("repeat transfer depended on gateway availability: %v, lookups=%d", err, lookups)
	}
	row := read(t, bench, conversationPath)
	custody := field[map[string]any](row, foldedCustodyField)
	marker := field[map[string]any](custody, interruptedNotesField)
	if row["finalization_engine"] != "python" || row["finalization_owner_epoch"] != intent.OwnerEpoch+1 ||
		row["finalization_job_id"] != receipt.JobID || !exactNotesReceipt(marker, receipt) ||
		custody[handbackRevision] != nil {
		t.Fatalf("unexpected interrupted handback state: %v", row)
	}
	guard := queue.GuardedForTest(t, req.Ref.Owner, intent.JobID)
	if _, _, err := store.BeginSync(t.Context(), guard, finalization.Claim{Intent: intent, Epoch: parked.Token}); !errors.Is(err, finalization.ErrStale) {
		t.Fatalf("old claimant after transfer: %v", err)
	}
	if err := service.RedriveFoldedSync(t.Context(), req.Ref, intent.Revision, intent.OwnerEpoch, parked.Token); !errors.Is(err, queue.ErrState) {
		t.Fatalf("Go redrive after transfer: %v", err)
	}
	bench.Mark(t, req.Ref.Owner, document{"wipe_status": "running"})
	if err := handback(parked.Token); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("deletion must win over duplicate handback: %v", err)
	}
}

func TestCompletedHandbackSealsEpochAndKeepsReceipts(t *testing.T) {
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
