package finalizationdocs

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestFoldedEmptyDiscardSettlesJobWithConversation(t *testing.T) {
	store, bench, req := setup(t)
	store.SyncOnly = true
	store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, fields map[string]any, version time.Time) error {
		return tx.UpdateAtVersion(ref, fields, version)
	}
	put(t, bench, conversationPath, document{
		"status": completed, "data_protection_level": "standard", "sync_content_revision": int64(1),
		pinAuthorityField: initialPinAuthority(), "finalization_engine": "pending", "finalization_owner_epoch": int64(1),
	})
	scope := queuetest.Admitting(t, req.Ref.Owner)
	intent, err := store.AdmitFoldedSync(t.Context(), scope, req, acceptFoldedReservation)
	if err != nil {
		t.Fatal(err)
	}
	guard := queuetest.Guarded(t, req.Ref.Owner, intent.JobID)
	claim := finalization.Claim{Intent: intent, Epoch: 1}
	if _, _, beginErr := store.BeginSync(t.Context(), guard, claim); beginErr != nil {
		t.Fatal(beginErr)
	}
	ref, err := conversationRef(req.Ref)
	if err != nil {
		t.Fatal(err)
	}
	stage := func(tx *docstore.Tx, _ map[string]any) error {
		return tx.Update(ref, document{
			"status": completed, "discarded": true, "summary_discard_receipted": true,
			"relevance_decision":                   document{"reason": "empty_transcript"},
			finalization.SyncMinimumDiscardedField: true,
			finalization.SyncMinimumRevisionField:  int64(1),
		})
	}
	fanout, err := store.SettleEmptyDiscard(t.Context(), guard, claim, stage)
	if err != nil || fanout.State != finalization.FanoutSettled {
		t.Fatalf("discard settle = %+v, %v", fanout, err)
	}
	row := read(t, bench, conversationPath)
	job := field[map[string]any](row, foldedCustodyField)
	if !field[bool](row, "discarded") || terminal(job) != finalization.TerminalComplete ||
		job["fanout_status"] != completed || job["go_fanout_sync_revision"] != int64(1) {
		t.Fatalf("conversation and job did not settle together: %+v", row)
	}
}
