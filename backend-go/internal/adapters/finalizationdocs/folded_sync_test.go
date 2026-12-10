package finalizationdocs

import (
	"context"
	"errors"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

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
		pinAuthorityField: initialPinAuthority(), "finalization_engine": "pending", "finalization_owner_epoch": int64(1)}
	put(t, bench, conversationPath, pending)
	kind := finalization.Declaration()
	kind.Formats = append(kind.Formats, finalization.FoldedSyncFormat)
	h := queuetest.Open(t, queuetest.Policy(), kind)
	service := finalization.Service{Queue: h.Store, Lifecycle: store, Folded: store}
	scope := queue.AdmittingForTest(t, req.Ref.Owner)
	intent := firstFoldedIntent(req.Ref)
	if _, err := service.StageFoldedSync(t.Context(), intent); err != nil {
		t.Fatal(err)
	}
	h.Start(map[string]queue.Handler{finalization.Kind: &service})
	job := h.Settled(intent.JobID)
	if *job.Outcome != queue.TerminalFenced {
		t.Fatalf("expiry job = %+v", job)
	}
	late, err := store.AdmitFoldedSync(t.Context(), scope, req, func(finalization.Intent, bool) error {
		t.Fatal("expired admission reached SQL")
		return nil
	})
	if err != nil || late != (finalization.Intent{}) {
		t.Fatalf("late admission = %v, %v", late, err)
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
		pinAuthorityField: initialPinAuthority(), "finalization_engine": "pending", "finalization_owner_epoch": int64(1)}
	scope := queue.AdmittingForTest(t, req.Ref.Owner)
	pending["large"] = strings.Repeat("s", foldedAdmissionBytes)
	put(t, bench, conversationPath, pending)
	if _, err := store.AdmitFoldedSync(t.Context(), scope, req, func(finalization.Intent, bool) error {
		t.Fatal("oversize admission reached SQL")
		return nil
	}); !errors.Is(err, ErrFoldedSize) {
		t.Fatalf("oversize admission = %v", err)
	}
	delete(pending, "large")
	put(t, bench, conversationPath, pending)
	intent, err := store.AdmitFoldedSync(t.Context(), scope, req, acceptFoldedReservation)
	if err != nil || intent != firstFoldedIntent(req.Ref) {
		t.Fatalf("admission = %v, %v", intent, err)
	}
	guard := queue.GuardedForTest(t, req.Ref.Owner, intent.JobID)
	if expired, err := store.ExpireFoldedSync(t.Context(), guard, intent); expired || err != nil {
		t.Fatalf("committed bind expired: %v %v", expired, err)
	}
	if bench.Exists(t, jobs+"/"+intent.JobID) {
		t.Fatal("canonical legacy job written")
	}
}

func firstFoldedIntent(ref finalization.Ref) finalization.Intent {
	return finalization.Intent{
		Ref: ref, JobID: finalization.JobID(ref, 1), Trigger: rules.SyncUpdate,
		OwnerEpoch: 2, Revision: 1, SourceRevision: 1,
	}
}

func acceptFoldedReservation(finalization.Intent, bool) error { return nil }

func TestFoldedSyncAdmissionRefusesHoldAndDeletionBeforeReservation(t *testing.T) {
	for _, tc := range []struct {
		name string
		want error
	}{
		{"processing hold", nil},
		{"account deletion", docstore.ErrOwnerDeleting},
		{"conversation tombstone", nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			store, bench, req := setup(t)
			store.SyncOnly = true
			source := document{"status": "completed", "data_protection_level": "standard", "sync_content_revision": int64(1),
				pinAuthorityField: initialPinAuthority(), "finalization_engine": "pending", "finalization_owner_epoch": int64(1)}
			switch tc.name {
			case "processing hold":
				source["sync_processing_hold"] = document{"held": true}
			case "account deletion":
				bench.Mark(t, req.Ref.Owner, document{"wipe_status": "running"})
			case "conversation tombstone":
				put(t, bench, "users/"+req.Ref.Owner+"/deleted_conversations/"+req.Ref.ID, document{"deleted": true})
			}
			put(t, bench, conversationPath, source)
			scope := queue.AdmittingForTest(t, req.Ref.Owner)
			intent, err := store.AdmitFoldedSync(t.Context(), scope, req, func(finalization.Intent, bool) error {
				t.Fatal("refused admission reached SQL")
				return nil
			})
			if !errors.Is(err, tc.want) || intent != (finalization.Intent{}) {
				t.Fatalf("admission = %v, %v, want %v", intent, err, tc.want)
			}
			if saved := read(t, bench, conversationPath); saved[foldedCustodyField] != nil {
				t.Fatalf("refused admission left Go custody: %+v", saved)
			}
		})
	}
}

func TestFoldedSyncAdmissionRetriesReservationAndReusesCommittedBinding(t *testing.T) {
	store, bench, req := setup(t)
	store.SyncOnly = true
	var bindAttempts int
	store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, fields map[string]any, version time.Time) error {
		bindAttempts++
		if bindAttempts == 1 {
			return status.Error(codes.Aborted, "retry fixture bind")
		}
		return tx.UpdateAtVersion(ref, fields, version)
	}
	put(t, bench, conversationPath, document{
		"status": "completed", "data_protection_level": "standard", "sync_content_revision": int64(1),
		pinAuthorityField: initialPinAuthority(), "finalization_engine": "pending", "finalization_owner_epoch": int64(1),
	})
	kind := finalization.Declaration()
	kind.Formats = append(kind.Formats, finalization.FoldedSyncFormat)
	h := queuetest.Open(t, queuetest.Policy(), kind)
	service := finalization.Service{Queue: h.Store, Lifecycle: store, Folded: store}
	req.Trigger, req.DispatchAvailable = rules.SyncUpdate, true
	req.PendingOwnerEpoch, req.ExpectedSourceRevision = 1, 1
	intent, err := service.Admit(t.Context(), req)
	if err != nil || intent != firstFoldedIntent(req.Ref) || bindAttempts != 2 {
		t.Fatalf("admission = %v, %v, binds = %d", intent, err, bindAttempts)
	}
	repeated, err := service.Admit(t.Context(), req)
	if err != nil || repeated != intent || bindAttempts != 2 {
		t.Fatalf("same-key retry = %v, %v, binds = %d", repeated, err, bindAttempts)
	}
	bench.Mark(t, req.Ref.Owner, document{"wipe_status": "running"})
	if _, err := service.Admit(t.Context(), req); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("same-key retry after account deletion = %v", err)
	}
}

type bindOnExpiry struct {
	Store
	admit queue.Admitting
}

func (s bindOnExpiry) ExpireFoldedSync(ctx context.Context, g queue.Guarded, intent finalization.Intent) (bool, error) {
	bound, err := s.AdmitFoldedSync(ctx, s.admit, finalization.AdmissionRequest{Ref: intent.Ref}, acceptFoldedReservation)
	if err != nil {
		return false, err
	}
	if bound != intent {
		return false, finalization.ErrStale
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
		pinAuthorityField: initialPinAuthority(), "finalization_engine": "pending", "finalization_owner_epoch": int64(1),
	})
	kind := finalization.Declaration()
	kind.Formats = append(kind.Formats, finalization.FoldedSyncFormat)
	policy := queuetest.Policy()
	policy.MaxAttempts = 1
	h := queuetest.Open(t, policy, kind)
	scope := queue.AdmittingForTest(t, req.Ref.Owner)
	service := &finalization.Service{Queue: h.Store, Lifecycle: store, Folded: bindOnExpiry{Store: store, admit: scope}}
	intent := firstFoldedIntent(req.Ref)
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
		pinAuthorityField: initialPinAuthority(),
		"uid":             req.Ref.Owner, "conversation_id": req.Ref.ID,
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
