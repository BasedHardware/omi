package finalizationdocs

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func initialPinAuthority() document {
	return document{"generation": int64(0), "protection": "enhanced"}
}

func TestSyncPinRequiresCurrentPrivacyAuthority(t *testing.T) {
	for _, change := range []string{"unchanged", "e2ee", "migration", "generation", "deletion", "tombstone"} {
		t.Run(change, func(t *testing.T) {
			store, bench, req := setup(t)
			store.SyncOnly = true
			store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, fields map[string]any, version time.Time) error {
				return tx.UpdateAtVersion(ref, fields, version)
			}
			req.PendingOwnerEpoch, req.ExpectedSourceRevision, req.OutboxWake = 1, 1, "wake"
			user := "users/" + req.Ref.Owner
			privacy := fmt.Sprintf("batch_pipeline_privacy/%x", sha256.Sum256([]byte(req.Ref.Owner)))
			wake := fmt.Sprintf("sync_reprocess_outbox/%x", sha256.Sum256([]byte(req.Ref.Owner+"\x00"+req.Ref.ID)))
			put(t, bench, user, document{"data_protection_level": "enhanced"})
			put(t, bench, conversationPath, document{
				"status": "completed", "data_protection_level": "enhanced", "sync_content_revision": int64(1),
				"finalization_engine": "pending", "finalization_owner_epoch": int64(1), pinAuthorityField: initialPinAuthority(),
			})
			put(t, bench, wake, document{
				"task_token": req.OutboxWake, "uid": req.Ref.Owner, "conversation_id": req.Ref.ID, "sync_hold": true, "due_at": 1.,
			})
			switch change {
			case "e2ee":
				put(t, bench, user, document{"data_protection_level": "e2ee"})
			case "migration":
				put(t, bench, user, document{"data_protection_level": "enhanced", "migration_status": document{}})
			case "generation":
				put(t, bench, privacy, document{"generation": int64(1), "purging": false, "blocked": false})
			case "deletion":
				bench.Mark(t, req.Ref.Owner, document{"wipe_status": "running"})
			case "tombstone":
				put(t, bench, user+"/deleted_conversations/"+req.Ref.ID, document{"deleted": true})
			}
			reserved := false
			intent, err := store.AdmitFoldedSync(t.Context(), queue.AdmittingForTest(t, req.Ref.Owner), req,
				func(finalization.Intent, bool) error { reserved = true; return nil })
			row := read(t, bench, conversationPath)
			if change == "unchanged" {
				if err != nil || !reserved || intent != firstFoldedIntent(req.Ref) || row[foldedCustodyField] == nil {
					t.Fatalf("current authority refused admission: intent=%v reserved=%v err=%v", intent, reserved, err)
				}
				put(t, bench, user, document{"data_protection_level": "e2ee"})
				guard := queue.GuardedForTest(t, req.Ref.Owner, intent.JobID)
				claim := finalization.Claim{Intent: intent, Epoch: 1}
				if reconcile, source, beginErr := store.BeginSync(t.Context(), guard, claim); source == nil || reconcile || beginErr != nil {
					t.Fatalf("lease must use the admitted binding: reconcile=%v err=%v", reconcile, beginErr)
				}
				_, settleErr := store.ApplyAndClaimFanout(t.Context(), guard, claim, true, false,
					func(*docstore.Tx, map[string]any) (bool, error) {
						t.Error("a protection change after bind allowed the settlement write")
						return false, nil
					})
				if !errors.Is(settleErr, finalization.ErrStale) {
					t.Fatalf("settlement did not fence changed authority: %v", settleErr)
				}
				return
			}
			if reserved || intent != (finalization.Intent{}) || row[foldedCustodyField] != nil {
				t.Fatalf("invalidated pin reserved or bound: intent=%v reserved=%v err=%v", intent, reserved, err)
			}
			if change == "e2ee" || change == "migration" || change == "generation" {
				if err != nil || row["finalization_engine"] != "python" || row["finalization_owner_epoch"] != int64(2) ||
					row[pinAuthorityField] != nil || bench.Exists(t, wake) {
					t.Fatalf("invalidated pin and exact wake were not retired: %v", err)
				}
			}
		})
	}
}
