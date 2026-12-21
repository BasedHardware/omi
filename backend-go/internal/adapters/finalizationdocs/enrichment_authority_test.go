package finalizationdocs

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// The source can change between the producer's pin, SQL admission and POST.
func TestEnrichmentPrecallAuthority(t *testing.T) {
	for _, name := range []string{"live", "owner_mismatch", "deleted", "tombstone", "absorption", "e2ee", "migrating", "byok", "generation", "purging", "changed", "hold", "missing_user"} {
		t.Run(name, func(t *testing.T) {
			s, b, req := setup(t)
			s.SyncOnly = true
			in := firstFoldedIntent(req.Ref)
			g := queuetest.Guarded(t, in.Ref.Owner, in.JobID)
			row := syncBinding(in, s.Clock.Now(), initialPinAuthority())
			delete(row, pinAuthorityField)
			row["sync_content_revision"] = int64(1)
			account := "users/" + in.Ref.Owner
			user := document{"data_protection_level": "enhanced"}
			privacy := fmt.Sprintf("batch_pipeline_privacy/%x", sha256.Sum256([]byte(in.Ref.Owner)))
			want := finalization.ErrStale
			switch name {
			case "live":
				want = nil
			case "owner_mismatch":
				row["finalization_owner_epoch"] = int64(3)
			case "deleted":
				b.Mark(t, in.Ref.Owner, document{"wipe_status": "running"})
				want = docstore.ErrOwnerDeleting
			case "tombstone":
				put(t, b, account+"/deleted_conversations/"+in.Ref.ID, document{"deleted": true})
			case "absorption":
				row["sync_merged_into"] = "survivor"
			case "e2ee":
				user["data_protection_level"] = "e2ee"
			case "migrating":
				user["migration_status"] = document{}
			case "byok":
				user["byok"] = document{"active": true}
			case "generation":
				put(t, b, privacy, document{"generation": int64(4)})
			case "purging":
				put(t, b, privacy, document{"purging": true})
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
			err := s.CheckFoldedNotes(t.Context(), g, in, 1)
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
