package finalizationdocs

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// The source can change between the producer's pin, SQL admission and POST.
func TestEnrichmentPrecallAuthority(t *testing.T) {
	var oracle struct {
		Privacy map[string]struct {
			Allowed bool  `json:"allowed"`
			Reads   int64 `json:"reads"`
			Writes  int64 `json:"writes"`
		} `json:"privacy"`
	}
	data, readErr := os.ReadFile("testdata/enrichment_gateway.json")
	if readErr != nil {
		t.Fatal(readErr)
	}
	if err := json.Unmarshal(data, &oracle); err != nil || len(oracle.Privacy) != 8 {
		t.Fatalf("privacy oracle: %v", err)
	}
	for _, name := range []string{"live", "owner_mismatch", "lease_replaced", "pin_replaced", "deleted", "batch_live_v1", "batch_sync_v1", "capture_group", "tombstone", "absorption", "e2ee", "migrating", "byok", "expired_byok", "missing_heartbeat", "generation", "purging", "changed", "hold", "missing_user"} {
		t.Run(name, func(t *testing.T) {
			var reads, writes atomic.Int64
			b := docstoretest.OpenAccounted(t, docstore.Accounting{Enabled: func(context.Context) bool { return true }, Read: func(_, _, _ string, n int) { reads.Add(int64(n)) }, Write: func(_, _, _ string) { writes.Add(1) }})
			s := Store{Docs: b.Store, Clock: clock.Fixed{T: time.Unix(2000, 0)}, SyncOnly: true}
			in := firstFoldedIntent(finalization.Ref{Owner: "fixture-owner", ID: "fixture-conversation"})
			g := queuetest.Guarded(t, in.Ref.Owner, in.JobID)
			row := syncBinding(in, s.Clock.Now(), initialPinAuthority())
			delete(row, pinAuthorityField)
			job := field[document](row, foldedCustodyField)
			job["status"], job[queueEpochField], job[wireEpochField], job["lease_epoch"] = leased, int64(1), int64(1), int64(1)
			gen := int64(0)
			row["sync_content_revision"] = int64(1)
			account := "users/" + in.Ref.Owner
			user := document{"data_protection_level": "enhanced"}
			privacy := fmt.Sprintf("batch_pipeline_privacy/%x", sha256.Sum256([]byte(in.Ref.Owner)))
			want := finalization.ErrStale
			switch name {
			case "live":
				want = nil
			case "lease_replaced":
				job[queueEpochField] = int64(2)
			case "pin_replaced":
				field[document](job, pinAuthorityField)["generation"] = int64(2)
			case "owner_mismatch":
				row["finalization_owner_epoch"] = int64(3)
			case "deleted":
				b.Mark(t, in.Ref.Owner, document{"wipe_status": "running"})
				want = docstore.ErrOwnerDeleting
			case "tombstone":
				put(t, b, account+"/deleted_conversations/"+in.Ref.ID, document{"deleted": true})
			case "batch_live_v1", "batch_sync_v1":
				row["record_lane_owner"] = name
			case "capture_group":
				row["capture_group"] = "new-group"
			case "absorption":
				row["sync_merged_into"] = "survivor"
			case "e2ee":
				user["data_protection_level"] = "e2ee"
			case "migrating":
				user["migration_status"] = document{}
			case "byok":
				user["byok"] = document{"active": true, "last_seen_at": s.Clock.Now().Add(-7 * 24 * time.Hour)}
			case "expired_byok":
				user["byok"] = document{"active": true, "last_seen_at": s.Clock.Now().Add(-7*24*time.Hour - time.Microsecond)}
				want = nil
			case "missing_heartbeat":
				user["byok"] = document{"active": true}
				want = nil
			case "generation":
				put(t, b, privacy, document{"generation": int64(4), "blocked": false, "purging": false})
			case "purging":
				put(t, b, privacy, document{"generation": int64(0), "blocked": false, "purging": true})
			case "changed":
				row["sync_content_revision"] = int64(2)
				want = finalization.ErrSourceChanged
			case "hold":
				row["sync_processing_hold"] = document{"held": true}
			}
			put(t, b, conversationPath, row)
			if name != "missing_user" {
				put(t, b, account, user)
			}
			err := s.CheckFoldedNotes(t.Context(), g, finalization.Claim{Intent: in, Epoch: 1}, 1, &gen)
			if py, matched := oracle.Privacy[name]; matched {
				if py.Allowed != (err == nil) || writes.Load() != py.Writes || reads.Load() != py.Reads {
					t.Fatalf("Python privacy mismatch: Go err=%v %dR/%dW Python=%+v", err, reads.Load(), writes.Load(), py)
				}
				t.Logf("privacy walk: Go %dR/%dW Python %dR/%dW", reads.Load(), writes.Load(), py.Reads, py.Writes)
			}
			if !errors.Is(err, want) {
				t.Fatalf("precall: got %v, want %v", err, want)
			}
		})
	}
}

func TestEnrichmentAdmissionRefusesForeignCustody(t *testing.T) {
	for _, lane := range []string{"batch_live_v1", "batch_sync_v1"} {
		s, b, req := setup(t)
		s.SyncOnly = true
		put(t, b, conversationPath, document{"record_lane_owner": lane, "status": "completed", "finalization_engine": "pending",
			"sync_content_revision": int64(1), "finalization_owner_epoch": int64(1), pinAuthorityField: initialPinAuthority()})
		s.StageSyncBind = func(*docstore.Tx, finalization.Ref, docstore.Ref, map[string]any, time.Time) error {
			t.Fatal("stole producer authority")
			return nil
		}
		intent, err := s.AdmitFoldedSync(t.Context(), queuetest.Admitting(t, req.Ref.Owner), req, func(finalization.Intent, bool) error {
			t.Fatal("reserved foreign work")
			return nil
		})
		if err != nil || intent != (finalization.Intent{}) {
			t.Fatalf("unexpected bind for %s: %v", lane, err)
		}
	}
}
