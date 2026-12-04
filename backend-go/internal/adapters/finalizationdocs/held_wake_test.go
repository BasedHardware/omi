package finalizationdocs

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestFoldedBindParksOnlyItsEnrolledWake(t *testing.T) {
	const key = "sync_reprocess_outbox/21cddadd046eac66195effb2625e1846239523c030e00c581619976be210d8cb"
	const token = "0123456789abcdef0123456789abcdef"
	for _, enrolled := range []bool{true, false} {
		name := "superseded"
		if enrolled {
			name = "enrolled"
		}
		t.Run(name, func(t *testing.T) {
			store, bench, req := setup(t)
			store.SyncOnly = true
			store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, path docstore.Ref, fields map[string]any, version time.Time) error {
				return tx.UpdateAtVersion(path, fields, version)
			}
			put(t, bench, conversationPath, document{
				"status": "completed", "data_protection_level": "standard", "sync_content_revision": int64(1),
				pinAuthorityField: initialPinAuthority(), "finalization_engine": "pending", "finalization_owner_epoch": int64(1),
			})
			taskToken := token
			if !enrolled {
				taskToken = "fedcba9876543210fedcba9876543210"
			}
			put(t, bench, key, document{
				"uid": req.Ref.Owner, "conversation_id": req.Ref.ID, "sync_hold": true,
				"task_token": taskToken, "due_at": float64(2000), "first_pending_at": 1000,
			})
			req.OutboxWake = token
			scope := queue.AdmittingForTest(t, req.Ref.Owner)
			if _, err := store.AdmitFoldedSync(t.Context(), scope, req, func(finalization.Intent, bool) error {
				return queue.ErrState
			}); !errors.Is(err, queue.ErrState) {
				t.Fatalf("refused reservation = %v", err)
			}
			if wake := read(t, bench, key); wake["task_token"] != taskToken || wake["dormant"] == true {
				t.Fatalf("unbound pin retired its wake: %v", wake)
			}
			intent, err := store.AdmitFoldedSync(t.Context(), scope, req, acceptFoldedReservation)
			if err != nil || intent != firstFoldedIntent(req.Ref) {
				t.Fatalf("bind = %v, %v", intent, err)
			}
			wake := read(t, bench, key)
			currentToken := field[string](wake, "task_token")
			if enrolled {
				if wake["dormant"] != true || wake["finalization_owner_parked"] != true ||
					wake["due_at"] != float64(2000+ownershipProbeSeconds) || currentToken == token || len(currentToken) != 32 ||
					wake["first_pending_at"] != int64(1000) {
					t.Fatalf("bound wake = %v", wake)
				}
			} else if currentToken != taskToken || wake["dormant"] == true {
				t.Fatalf("superseded producer touched newer wake: %v", wake)
			}
			repeated, err := store.AdmitFoldedSync(t.Context(), scope, req, acceptFoldedReservation)
			if err != nil || repeated != intent || read(t, bench, key)["task_token"] != currentToken {
				t.Fatalf("repeated admission = %v, %v", repeated, err)
			}
		})
	}
}
