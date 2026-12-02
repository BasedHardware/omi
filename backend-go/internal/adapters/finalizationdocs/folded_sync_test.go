package finalizationdocs

import (
	"context"
	"errors"
	"strings"
	"sync/atomic"
	"testing"
	"time"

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
	claim := finalization.Claim{Intent: intent, Epoch: 1, Initializing: true}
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

func TestFoldedSyncExpirySealsPausedProducerBeforeSQLFences(t *testing.T) {
	store, bench, req := setup(t)
	store.SyncOnly = true
	store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, fields map[string]any, version time.Time) error {
		return tx.UpdateAtVersion(ref, fields, version)
	}
	pending := document{"status": "completed", "data_protection_level": "standard", "sync_content_revision": int64(1),
		"finalization_engine": "pending", "finalization_owner_epoch": int64(1)}
	put(t, bench, conversationPath, pending)
	kind := finalization.Declaration()
	kind.Formats = append(kind.Formats, finalization.FoldedSyncFormat)
	h := queuetest.Open(t, queuetest.Policy(), kind)
	service := finalization.Service{Queue: h.Store, Lifecycle: store, Folded: store}
	scope := queue.AdmittingForTest(t, req.Ref.Owner)
	plan, err := store.PlanFoldedSync(t.Context(), scope, req.Ref)
	intent := plan.Intent
	if err != nil || intent.OwnerEpoch != 2 {
		t.Fatalf("plan = %+v %v", intent, err)
	}
	if _, err := service.StageFoldedSync(t.Context(), intent); err != nil {
		t.Fatal(err)
	}
	h.Start(map[string]queue.Handler{finalization.Kind: &service})
	job := h.Settled(intent.JobID)
	if *job.Outcome != queue.TerminalFenced {
		t.Fatalf("expiry job = %+v", job)
	}
	if err := store.BindFoldedSync(t.Context(), scope, plan); !errors.Is(err, finalization.ErrStale) {
		t.Fatalf("late bind = %v", err)
	}
	if row := read(t, bench, conversationPath); row["finalization_engine"] != "python" ||
		row["finalization_owner_epoch"] != int64(2) || row[foldedCustodyField] != nil {
		t.Fatalf("late custody survived SQL expiry: %v", row)
	}
}

func TestFoldedSyncBindWinsExpiryAndRefusesOversize(t *testing.T) {
	store, bench, req := setup(t)
	store.SyncOnly = true
	store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, fields map[string]any, version time.Time) error {
		return tx.UpdateAtVersion(ref, fields, version)
	}
	pending := document{"status": "completed", "data_protection_level": "standard", "sync_content_revision": int64(1),
		"finalization_engine": "pending", "finalization_owner_epoch": int64(1)}
	scope := queue.AdmittingForTest(t, req.Ref.Owner)
	pending["large"] = strings.Repeat("s", foldedAdmissionBytes)
	put(t, bench, conversationPath, pending)
	if _, err := store.PlanFoldedSync(t.Context(), scope, req.Ref); !errors.Is(err, ErrFoldedSize) {
		t.Fatalf("oversize plan = %v", err)
	}
	delete(pending, "large")
	put(t, bench, conversationPath, pending)
	plan, err := store.PlanFoldedSync(t.Context(), scope, req.Ref)
	intent := plan.Intent
	if err != nil {
		t.Fatal(err)
	}
	if err := store.BindFoldedSync(t.Context(), scope, plan); err != nil {
		t.Fatal(err)
	}
	guard := queue.GuardedForTest(t, req.Ref.Owner, intent.JobID)
	if expired, err := store.ExpireFoldedSync(t.Context(), guard, intent); expired || err != nil {
		t.Fatalf("committed bind expired: %v %v", expired, err)
	}
	if bench.Exists(t, jobs+"/"+intent.JobID) {
		t.Fatal("canonical legacy job written")
	}
}

func TestFoldedSyncRefusesSourceThatEntersHoldBeforeBind(t *testing.T) {
	store, bench, req := setup(t)
	store.SyncOnly = true
	store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, fields map[string]any, version time.Time) error {
		return tx.UpdateAtVersion(ref, fields, version)
	}
	source := document{"status": "completed", "data_protection_level": "standard", "sync_content_revision": int64(1),
		"finalization_engine": "pending", "finalization_owner_epoch": int64(1)}
	put(t, bench, conversationPath, source)
	scope := queue.AdmittingForTest(t, req.Ref.Owner)
	plan, err := store.PlanFoldedSync(t.Context(), scope, req.Ref)
	if err != nil || plan.Bound || !plan.Intent.FoldedSync() {
		t.Fatalf("plan before hold = %+v, %v, %v", plan.Intent, plan.Bound, err)
	}

	source["sync_processing_hold"] = document{"held": true}
	put(t, bench, conversationPath, source)
	if err := store.BindFoldedSync(t.Context(), scope, plan); !errors.Is(err, finalization.ErrStale) {
		t.Fatalf("bind after hold = %v", err)
	}
	if plan, err := store.PlanFoldedSync(t.Context(), scope, req.Ref); err != nil || plan.Bound || plan.Intent != (finalization.Intent{}) {
		t.Fatalf("plan after hold = %+v, %v, %v", plan.Intent, plan.Bound, err)
	}
	row := read(t, bench, conversationPath)
	if row["finalization_engine"] != "pending" || row["finalization_owner_epoch"] != int64(1) ||
		row[foldedCustodyField] != nil || !field[bool](field[map[string]any](row, "sync_processing_hold"), "held") {
		t.Fatalf("hold changed custody: %+v", row)
	}
}

func TestFoldedSyncPlanRechecksVersionAndDeletionAtBind(t *testing.T) {
	for _, tc := range []struct {
		name string
		want error
	}{
		{"metadata", nil},
		{"account deletion", docstore.ErrOwnerDeleting},
		{"conversation tombstone", finalization.ErrStale},
	} {
		t.Run(tc.name, func(t *testing.T) {
			store, bench, req := setup(t)
			store.SyncOnly = true
			store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, fields map[string]any, version time.Time) error {
				return tx.UpdateAtVersion(ref, fields, version)
			}
			source := document{"status": "completed", "data_protection_level": "standard", "sync_content_revision": int64(1),
				"finalization_engine": "pending", "finalization_owner_epoch": int64(1)}
			put(t, bench, conversationPath, source)
			scope := queue.AdmittingForTest(t, req.Ref.Owner)
			plan, err := store.PlanFoldedSync(t.Context(), scope, req.Ref)
			if err != nil || plan.SourceVersion.IsZero() {
				t.Fatalf("plan = %+v, %v", plan.Intent, err)
			}
			switch tc.name {
			case "metadata":
				source["title"] = "updated"
				put(t, bench, conversationPath, source)
			case "account deletion":
				bench.Mark(t, req.Ref.Owner, document{"wipe_status": "running"})
			case "conversation tombstone":
				put(t, bench, "users/"+req.Ref.Owner+"/deleted_conversations/"+req.Ref.ID, document{"deleted": true})
			}
			if err := store.BindFoldedSync(t.Context(), scope, plan); !errors.Is(err, tc.want) {
				t.Fatalf("bind error = %v, want %v", err, tc.want)
			}
			saved := read(t, bench, conversationPath)
			if tc.want == nil {
				if saved["title"] != "updated" || saved["finalization_job_id"] != plan.Intent.JobID {
					t.Fatalf("compatible update was lost or did not bind: %+v", saved)
				}
			} else if saved[foldedCustodyField] != nil {
				t.Fatalf("deletion fence left Go custody: %+v", saved)
			}
		})
	}
}

type bindOnExpiry struct {
	Store
	admit queue.Admitting
}

func (s bindOnExpiry) ExpireFoldedSync(ctx context.Context, g queue.Guarded, intent finalization.Intent) (bool, error) {
	if err := s.BindFoldedSync(ctx, s.admit, finalization.FoldedSyncPlan{Intent: intent}); err != nil {
		return false, err
	}
	return s.Store.ExpireFoldedSync(ctx, g, intent)
}

type initializeOnly struct{ *finalization.Service }

func (h initializeOnly) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	if run.Job().Initializing {
		return h.Service.Work(ctx, run)
	}
	return queue.Done()
}

func TestFoldedSyncBindDuringExhaustionReactivatesSameSQLJob(t *testing.T) {
	store, bench, req := setup(t)
	store.SyncOnly = true
	store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, fields map[string]any, version time.Time) error {
		return tx.UpdateAtVersion(ref, fields, version)
	}
	put(t, bench, conversationPath, document{
		"status": "completed", "data_protection_level": "standard", "sync_content_revision": int64(1),
		"finalization_engine": "pending", "finalization_owner_epoch": int64(1),
	})
	kind := finalization.Declaration()
	kind.Formats = append(kind.Formats, finalization.FoldedSyncFormat)
	policy := queuetest.Policy()
	policy.MaxAttempts = 1
	h := queuetest.Open(t, policy, kind)
	scope := queue.AdmittingForTest(t, req.Ref.Owner)
	service := &finalization.Service{Queue: h.Store, Lifecycle: store, Folded: bindOnExpiry{Store: store, admit: scope}}
	plan, err := store.PlanFoldedSync(t.Context(), scope, req.Ref)
	intent := plan.Intent
	if err != nil {
		t.Fatal(err)
	}
	staged, err := service.StageFoldedSync(t.Context(), intent)
	if err != nil {
		t.Fatal(err)
	}
	h.Start(map[string]queue.Handler{finalization.Kind: initializeOnly{service}})
	job := h.Settled(intent.JobID)
	if *job.Outcome != queue.TerminalSuccess || !job.CreatedAt.Equal(staged.CreatedAt) || job.Initializing || job.BudgetRequeues != 0 {
		t.Fatalf("binding did not recover the original SQL job: %+v", job)
	}
	if row := read(t, bench, conversationPath); row["finalization_engine"] != "go" || row["finalization_job_id"] != intent.JobID {
		t.Fatalf("winning bind was replaced: %v", row)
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
	if _, _, err := store.BeginSync(t.Context(), guard, claim); !errors.Is(err, finalization.ErrStale) {
		t.Fatalf("conversation tombstone = %v", err)
	}
	if _, err := bench.Raw.Doc(conversationPath).Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	_, _, err := store.BeginSync(t.Context(), guard, claim)
	if !errors.Is(err, docstore.ErrMissing) || queue.FromError(err, finalization.CauseStore) != queue.Fence(finalization.CauseStale) {
		t.Fatalf("missing folded source must fence directly: %v", err)
	}
	initializing := claim
	initializing.Initializing = true
	if _, _, err := store.BeginSync(t.Context(), guard, initializing); !errors.Is(err, finalization.ErrFoldedUnbound) {
		t.Fatalf("missing source for initializing claim = %v", err)
	}
	bench.Mark(t, req.Ref.Owner, document{"wipe_status": "running"})
	if _, _, err := store.BeginSync(t.Context(), guard, claim); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("account deletion marker = %v", err)
	}
}
