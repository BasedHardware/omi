package finalizationdocs

import (
	"encoding/json"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestTombstonePreventsCaptureBinding(t *testing.T) {
	t.Parallel()
	store, bench, req := setup(t)
	put(t, bench, "users/"+req.Ref.Owner+"/deleted_conversations/"+req.Ref.ID, document{"conversation_id": req.Ref.ID})
	intent, err := store.Admit(t.Context(), queue.AdmittingForTest(t, req.Ref.Owner), req, decide)
	if err != nil || intent.JobID != "" || bench.Exists(t, jobs+"/"+finalization.JobID(req.Ref, 1)) ||
		read(t, bench, conversationPath)["status"] != "in_progress" {
		t.Fatalf("admitted tombstoned conversation: %+v %v", intent, err)
	}
}

func TestTombstoneRetiresQuietWakeAndPreventsRearm(t *testing.T) {
	t.Parallel()
	store, bench, ref := quietFixture(t)
	a := queue.AdmittingForTest(t, ref.Owner)
	check, err := store.ArmQuiet(t.Context(), a, ref, 30, false)
	if err != nil {
		t.Fatal(err)
	}
	store.Clock = clock.Fixed{T: check.Due}
	setRecordingLease(t, bench, ref, check.Due)
	put(t, bench, "users/"+ref.Owner+"/deleted_conversations/"+ref.ID, document{"conversation_id": ref.ID})
	wake, err := store.WakeQuiet(t.Context(), a, check)
	if err != nil || wake.Action != rules.QuietRetire {
		t.Errorf("wake after deletion: %+v %v", wake, err)
	}
	next, err := store.ArmQuiet(t.Context(), a, ref, 60, true)
	if err != nil || next.Generation != 0 || read(t, bench, jobs+"/"+finalization.QuietID(ref))["status"] != quietDone ||
		read(t, bench, conversationPath)["listen_finalization_requires_byok"] != false {
		t.Fatalf("rearmed deleted conversation: %+v %v", next, err)
	}
}

func TestTombstoneFencesUnchangedInlineRevision(t *testing.T) {
	t.Parallel()
	store, bench, req := setup(t)
	put(t, bench, conversationPath, document{"status": "completed", "data_protection_level": "standard"})
	snapshot, err := bench.Raw.Doc(conversationPath).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	put(t, bench, "users/"+req.Ref.Owner+"/deleted_conversations/"+req.Ref.ID, document{"conversation_id": req.Ref.ID})
	err = store.CommitInlineSyncRevision(t.Context(), queue.AdmittingForTest(t, req.Ref.Owner), req.Ref, 0, snapshot.UpdateTime,
		[]json.RawMessage{json.RawMessage(`{"text":"late"}`)})
	if !errors.Is(err, finalization.ErrStale) || read(t, bench, conversationPath)["transcript_segments"] != nil {
		t.Fatalf("late transcript accepted: %v", err)
	}
}

func TestMergeRefusesDeletedSourceBeforeRetraction(t *testing.T) {
	t.Parallel()
	store, bench, a, claim, base := cleanupFixture(t)
	row := read(t, bench, base+"a")
	row["is_deleted"] = true
	put(t, bench, base+"a", row)
	retractions := recordedRetraction{}
	store.MergeRetraction = retractions
	err := store.CleanupMergeSource(t.Context(), a, claim, "a")
	if !errors.Is(err, finalization.ErrStale) || retractions["a"] != 0 || !bench.Exists(t, base+"a") {
		t.Fatalf("cleanup proceeded after deletion: %v", err)
	}
}

func TestMergeDeletionFencesAdmissionSealAndRollback(t *testing.T) {
	t.Parallel()
	store, bench, req := setup(t)
	owner := req.Ref.Owner
	a := queue.AdmittingForTest(t, owner)
	base := "users/" + owner + "/conversations/"
	put(t, bench, base+"a", document{"status": "completed"})
	put(t, bench, base+"b", document{"status": "completed", "is_deleted": true})
	merge := finalization.MergeRequest{Owner: owner, Sources: []string{"a", "b"}}
	if _, err := store.AdmitMerge(t.Context(), a, merge); !errors.Is(err, finalization.ErrStale) {
		t.Fatalf("admitted deleted source: %v", err)
	}
	put(t, bench, base+"b", document{"status": "completed"})
	job, err := store.AdmitMerge(t.Context(), a, merge)
	if err != nil {
		t.Fatal(err)
	}
	claim, err := store.ClaimMerge(t.Context(), a, owner, job.ID, job.Generation)
	if err != nil {
		t.Fatal(err)
	}
	row := read(t, bench, base+"b")
	row["is_deleted"] = true
	put(t, bench, base+"b", row)
	if sealErr := store.RenewMerge(t.Context(), a, claim, true); !errors.Is(sealErr, finalization.ErrStale) {
		t.Fatalf("sealed deleted source: %v", sealErr)
	}
	store.Clock = clock.Fixed{T: claim.LeaseUntil}
	work, err := store.BeginMergeRecovery(t.Context(), a, owner, job.ID)
	if err != nil {
		t.Fatal(err)
	}
	if rollbackErr := store.FinishMergeRollback(t.Context(), a, work.Job); rollbackErr != nil {
		t.Fatal(rollbackErr)
	}
	if read(t, bench, base+"a")["status"] != "completed" || read(t, bench, base+"b")["merge_job_id"] != job.ID {
		t.Fatal("rollback must release only the live source")
	}
}
