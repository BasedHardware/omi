package finalizationdocs

import (
	"errors"
	"testing"
	"time"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestFoldedBindParksOnlyItsEnrolledWake(t *testing.T) {
	const key = "sync_reprocess_outbox/21cddadd046eac66195effb2625e1846239523c030e00c581619976be210d8cb"
	const token = "0123456789abcdef0123456789abcdef"
	for _, name := range []string{"legacy", "versioned", "changed_due", "superseded", "missing"} {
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
			wakeDoc := bench.Raw.Doc(key)
			seen, setErr := wakeDoc.Set(t.Context(), document{
				"uid": req.Ref.Owner, "conversation_id": req.Ref.ID, "sync_hold": true,
				"task_token": token, "due_at": float64(2000), "first_pending_at": 1000,
			})
			if setErr != nil {
				t.Fatal(setErr)
			}
			req.OutboxWake = token
			if name != "legacy" {
				req.OutboxSnapshot = finalization.OutboxSnapshot{UpdateTime: seen.UpdateTime, DueAt: 2000}
			}
			scope := queuetest.Admitting(t, req.Ref.Owner)
			if _, err := store.AdmitFoldedSync(t.Context(), scope, req, func(finalization.Intent, bool) error {
				return queue.ErrState
			}); !errors.Is(err, queue.ErrState) {
				t.Fatalf("refused reservation = %v", err)
			}
			if wake := read(t, bench, key); wake["task_token"] != token || wake["dormant"] == true {
				t.Fatalf("unbound pin retired its wake: %v", wake)
			}
			due := float64(2000)
			taskToken := token
			switch name {
			case "changed_due":
				due = 3000
			case "superseded":
				taskToken = "fedcba9876543210fedcba9876543210"
			}
			switch name {
			case "missing":
				if _, err := wakeDoc.Delete(t.Context()); err != nil {
					t.Fatal(err)
				}
			case "superseded", "changed_due":
				put(t, bench, key, document{
					"uid": req.Ref.Owner, "conversation_id": req.Ref.ID, "sync_hold": true,
					"task_token": taskToken, "due_at": due, "first_pending_at": 1000,
				})
			}
			reservations := 0
			intent, err := store.AdmitFoldedSync(t.Context(), scope, req, func(in finalization.Intent, bound bool) error {
				reservations++
				if in != firstFoldedIntent(req.Ref) || bound {
					t.Fatalf("reservation changed on retry: %v, bound=%v", in, bound)
				}
				return nil
			})
			if err != nil || intent != firstFoldedIntent(req.Ref) {
				t.Fatalf("bind = %v, %v", intent, err)
			}
			wantReservations := 1
			if name == "superseded" || name == "changed_due" || name == "missing" {
				wantReservations = 2
			}
			if reservations != wantReservations {
				t.Fatalf("reservations = %d, want %d", reservations, wantReservations)
			}
			if name == "missing" {
				if _, getErr := wakeDoc.Get(t.Context()); status.Code(getErr) != codes.NotFound {
					t.Fatalf("missing wake was recreated: %v", getErr)
				}
				return
			}
			wake := read(t, bench, key)
			currentToken := field[string](wake, "task_token")
			if name != "superseded" {
				if wake["dormant"] != true || wake["finalization_owner_parked"] != true ||
					wake["due_at"] != due+ownershipProbeSeconds || currentToken == token || len(currentToken) != 32 ||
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
