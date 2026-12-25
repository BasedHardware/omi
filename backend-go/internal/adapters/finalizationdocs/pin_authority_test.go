package finalizationdocs

import (
	"crypto/sha256"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func initialPinAuthority() document {
	return document{"generation": int64(0), "protection": "enhanced", "expires_at": time.Unix(2300, 0)}
}

func TestSyncBindUsesAdmissionPrivacyAndLiveErasure(t *testing.T) {
	for _, change := range []string{"unchanged", "e2ee", "migration", "generation", "expired-pin", "missing-pin", "deletion", "tombstone"} {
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
			case "expired-pin":
				store.Clock = clock.Fixed{T: time.Unix(2300, 0)}
			case "missing-pin":
				put(t, bench, conversationPath, document{
					"status": "completed", "data_protection_level": "enhanced", "sync_content_revision": int64(1),
					"finalization_engine": "pending", "finalization_owner_epoch": int64(1),
				})
			case "deletion":
				bench.Mark(t, req.Ref.Owner, document{"wipe_status": "running"})
			case "tombstone":
				put(t, bench, user+"/deleted_conversations/"+req.Ref.ID, document{"deleted": true})
			}
			reserved := false
			intent, err := store.AdmitFoldedSync(t.Context(), queuetest.Admitting(t, req.Ref.Owner), req,
				func(finalization.Intent, bool) error { reserved = true; return nil })
			row := read(t, bench, conversationPath)
			switch change {
			case "unchanged", "e2ee", "migration", "generation":
				if err != nil || !reserved || intent != firstFoldedIntent(req.Ref) || row[foldedCustodyField] == nil {
					t.Fatalf("stored authority refused admission: intent=%v reserved=%v err=%v", intent, reserved, err)
				}
			case "expired-pin", "missing-pin", "deletion", "tombstone":
				if reserved || intent != (finalization.Intent{}) || row[foldedCustodyField] != nil {
					t.Fatalf("unavailable source reserved or bound: intent=%v reserved=%v err=%v", intent, reserved, err)
				}
				if (change == "expired-pin" || change == "missing-pin") && (err != nil || row["finalization_engine"] != "python" ||
					row["finalization_owner_epoch"] != int64(2) || !bench.Exists(t, wake)) {
					t.Fatalf("expired or legacy pin did not return to Python with its wake: %v", err)
				}
				if (change == "deletion" || change == "tombstone") && (row["finalization_engine"] != "pending" || !bench.Exists(t, wake)) {
					t.Fatal("erasure or tombstone allowed a write to the source or wake")
				}
			}
		})
	}
}
