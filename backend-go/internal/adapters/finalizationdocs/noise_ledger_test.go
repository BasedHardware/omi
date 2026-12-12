package finalizationdocs

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestFoldedEmptyDiscardSettlesJobWithConversation(t *testing.T) {
	store, bench, req := setup(t)
	store.SyncOnly = true
	store.SummaryLedgerTTL = 26 * time.Hour
	store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, fields map[string]any, version time.Time) error {
		return tx.UpdateAtVersion(ref, fields, version)
	}
	put(t, bench, conversationPath, document{
		"status": completed, "data_protection_level": "standard", "sync_content_revision": int64(1),
		pinAuthorityField: initialPinAuthority(), "finalization_engine": "pending", "finalization_owner_epoch": int64(1),
	})
	scope := queue.AdmittingForTest(t, req.Ref.Owner)
	intent, err := store.AdmitFoldedSync(t.Context(), scope, req, acceptFoldedReservation)
	if err != nil {
		t.Fatal(err)
	}
	guard := queue.GuardedForTest(t, req.Ref.Owner, intent.JobID)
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
	ledgerPath := "users/" + req.Ref.Owner + "/pipeline_ledger/" + req.Ref.ID
	if ledger := read(t, bench, ledgerPath); ledger["stage"] != noiseStage {
		t.Fatalf("missing discard observation: %+v", ledger)
	}
}

func TestFoldedEmptyDiscardLedgerReconcilesWithoutResurrectingErasedRows(t *testing.T) {
	testFoldedLedgerReconciliation(t, true, false)
}

func TestFoldedRichSummaryLedgerReconcilesWithoutResurrectingErasedRows(t *testing.T) {
	testFoldedLedgerReconciliation(t, false, false)
}

func TestFoldedCommittedFanoutObservesLedgerWhenReconciliationClosesJob(t *testing.T) {
	testFoldedLedgerReconciliation(t, false, true)
}

func TestFoldedLedgerUsesTheSnapshotBeforeTheReceiptWrite(t *testing.T) {
	for _, name := range []string{"rich summary", "empty discard"} {
		t.Run(name, func(t *testing.T) {
			store, bench, req := setup(t)
			store.SyncOnly = true
			store.SummaryLedgerTTL = 26 * time.Hour
			store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, fields map[string]any, version time.Time) error {
				return tx.UpdateAtVersion(ref, fields, version)
			}
			put(t, bench, conversationPath, document{
				"status": completed, "data_protection_level": "standard", "sync_content_revision": int64(1),
				pinAuthorityField: initialPinAuthority(), "finalization_engine": "pending", "finalization_owner_epoch": int64(1),
			})
			scope := queue.AdmittingForTest(t, req.Ref.Owner)
			intent, err := store.AdmitFoldedSync(t.Context(), scope, req, acceptFoldedReservation)
			if err != nil {
				t.Fatal(err)
			}
			guard := queue.GuardedForTest(t, req.Ref.Owner, intent.JobID)
			claim := finalization.Claim{Intent: intent, Epoch: 1}
			if _, _, beginErr := store.BeginSync(t.Context(), guard, claim); beginErr != nil {
				t.Fatal(beginErr)
			}
			raw := bench.Raw.Doc(conversationPath)
			before, err := raw.Get(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			ref, err := conversationRef(req.Ref)
			if err != nil {
				t.Fatal(err)
			}
			proof := document{
				"source_revision": before.UpdateTime.UnixMicro(), "sync_content_revision": int64(1),
				"job_id": intent.JobID, "finalization_revision": intent.Revision,
			}
			patch := document{
				"status": completed, foldedCustodyField + ".summary_ledger_source": proof,
			}
			withoutObserver := store
			withoutObserver.SummaryLedgerTTL = 0
			wantStage, revisionDelta := "done", int64(1)
			switch name {
			case "rich summary":
				notesAt := store.Clock.Now().UTC()
				proof["notes_written_at"], patch["notes_written_at"] = notesAt, notesAt
				patch["summary_completed_at"], patch["summary_output_present"] = float64(notesAt.UnixMicro())/1e6, true
				patch["go_sync_inline_fanout_epoch"], patch["go_sync_inline_fanout_revision"] = claim.Epoch, int64(1)
				if _, err := withoutObserver.ApplyAndClaimFanout(t.Context(), guard, claim, true, false, func(tx *docstore.Tx, _ map[string]any) (bool, error) {
					return true, tx.Update(ref, patch)
				}); err != nil {
					t.Fatal(err)
				}
				if state, err := withoutObserver.CompleteFanout(t.Context(), guard, claim, false, false); err != nil || state != finalization.TerminalComplete {
					t.Fatalf("complete fanout: %v %v", state, err)
				}
			case "empty discard":
				patch["discarded"], patch["summary_discard_receipted"] = true, true
				patch[finalization.SyncMinimumRevisionField], patch[finalization.SyncMinimumDiscardedField] = int64(1), true
				patch["relevance_decision"] = document{"reason": "empty_transcript"}
				_, err := withoutObserver.SettleEmptyDiscard(t.Context(), guard, claim, func(tx *docstore.Tx, _ map[string]any) error {
					return tx.Update(ref, patch)
				})
				if err != nil {
					t.Fatal(err)
				}
				wantStage, revisionDelta = noiseStage, 0
			}
			updated := read(t, bench, conversationPath)
			updated["user_title"] = "Edited after the receipt"
			if name == "rich summary" {
				updated["notes_written_at"] = store.Clock.Now().Add(time.Minute)
			}
			put(t, bench, conversationPath, updated)
			claim.Epoch++
			if state, err := store.ReconcileCompletion(t.Context(), guard, claim); err != nil || state != finalization.TerminalComplete {
				t.Fatalf("reconcile: %v %v", state, err)
			}
			path := "users/" + req.Ref.Owner + "/pipeline_ledger/" + req.Ref.ID
			ledger := read(t, bench, path)
			hops := field[[]any](ledger, "transitions")
			want := before.UpdateTime.UnixMicro()
			if ledger["stage"] != wantStage || ledger["revision"] != want+revisionDelta || len(hops) != int(revisionDelta)+1 {
				t.Fatalf("ledger anchored to the wrong source: %+v, want revision %d", ledger, want+revisionDelta)
			}
			if first, ok := hops[0].(map[string]any); !ok || first["revision"] != want {
				t.Fatalf("first transition revision = %v, want %d", first["revision"], want)
			}
		})
	}
}

func testFoldedLedgerReconciliation(t *testing.T, discard, committedFanout bool) {
	t.Helper()
	store, bench, req := setup(t)
	store.SyncOnly = true
	store.SummaryLedgerTTL = 26 * time.Hour
	store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, fields map[string]any, version time.Time) error {
		return tx.UpdateAtVersion(ref, fields, version)
	}
	put(t, bench, conversationPath, document{
		"status": completed, "data_protection_level": "standard", "sync_content_revision": int64(1),
		pinAuthorityField: initialPinAuthority(), "finalization_engine": "pending", "finalization_owner_epoch": int64(1),
	})
	scope := queue.AdmittingForTest(t, req.Ref.Owner)
	intent, err := store.AdmitFoldedSync(t.Context(), scope, req, acceptFoldedReservation)
	if err != nil {
		t.Fatal(err)
	}
	guard := queue.GuardedForTest(t, req.Ref.Owner, intent.JobID)
	claim := finalization.Claim{Intent: intent, Epoch: 1}
	if _, _, err := store.BeginSync(t.Context(), guard, claim); err != nil {
		t.Fatal(err)
	}
	row := read(t, bench, conversationPath)
	row["status"] = completed
	wantStage, wantHops := noiseStage, 2
	if discard {
		row["discarded"] = true
		row["summary_discard_receipted"] = true
		row["relevance_decision"] = document{"reason": "empty_transcript"}
		row[finalization.SyncMinimumDiscardedField] = true
		row[finalization.SyncMinimumRevisionField] = int64(1)
		row[finalization.EmptyDiscardFanoutEpochField] = claim.Epoch
	} else {
		notesAt := store.Clock.Now().UTC()
		row["notes_written_at"] = notesAt
		row["summary_completed_at"] = float64(notesAt.UnixMicro()) / 1e6
		row["summary_output_present"] = true
		row["go_sync_inline_fanout_epoch"] = claim.Epoch
		row["go_sync_inline_fanout_revision"] = int64(1)
		wantStage, wantHops = "done", 3
	}
	put(t, bench, conversationPath, row)

	ledgerPath := "users/" + req.Ref.Owner + "/pipeline_ledger/" + req.Ref.ID
	put(t, bench, ledgerPath, document{
		"stage": "sealed", "revision": int64(1), "attempt": int64(1), "admitted_at": float64(1),
		"transitions": []document{{"stage": "sealed", "at": float64(1), "revision": int64(1)}},
	})
	if committedFanout {
		// An earlier worker committed fanout and left the job leased.
		job := field[map[string]any](row, foldedCustodyField)
		job["fanout_status"], job["go_fanout_sync_revision"] = completed, int64(1)
		put(t, bench, conversationPath, row)
	} else {
		// Simulate a worker exiting after the real commit and before accounting.
		withoutObserver := store
		withoutObserver.SummaryLedgerTTL = 0
		if state, err := withoutObserver.CompleteFanout(t.Context(), guard, claim, false, false); err != nil || state != finalization.TerminalComplete {
			t.Fatalf("fanout: %v %v", state, err)
		}
		claim.Epoch++
	}
	if state, err := store.ReconcileCompletion(t.Context(), guard, claim); err != nil || state != finalization.TerminalComplete {
		t.Fatalf("reconcile: %v %v", state, err)
	}
	ledger := bench.Raw.Doc(ledgerPath)
	snapshot, readErr := ledger.Get(t.Context())
	if readErr != nil {
		t.Fatal(readErr)
	}
	written := snapshot.Data()
	history := field[[]any](written, "transitions")
	if written["stage"] != wantStage || written["terminal"] != true || written["admitted_at"] != float64(1) ||
		written["attempt"] != int64(wantHops) || len(history) != wantHops || written["deadline_at"] != nil {
		t.Fatalf("summary ledger transition: %+v", written)
	}
	if !discard && (field[map[string]any](document{"hop": history[1]}, "hop")["stage"] != "noted" ||
		written["home_ready_at"] == nil || written["episode_done_at"] == nil) {
		t.Fatalf("summary ledger skipped the Home-ready transition: %+v", written)
	}
	if !discard {
		// A metadata write changes the source document version, but leaves
		// the first-summary receipt and ledger revision intact.
		source := read(t, bench, conversationPath)
		source["user_title"] = "Updated title"
		put(t, bench, conversationPath, source)
	}
	if _, err := store.ReconcileCompletion(t.Context(), guard, claim); err != nil {
		t.Fatal(err)
	}
	if again, err := ledger.Get(t.Context()); err != nil || !again.UpdateTime.Equal(snapshot.UpdateTime) {
		t.Fatalf("retry changed the ledger: %v", err)
	}

	if _, err := ledger.Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	tombstonePath := "users/" + req.Ref.Owner + "/deleted_conversations/" + req.Ref.ID
	put(t, bench, tombstonePath, document{"deleted": true})
	if state, err := store.ReconcileCompletion(t.Context(), guard, claim); err != nil || state != finalization.TerminalStale {
		t.Fatalf("tombstoned reconciliation: %v %v", state, err)
	}
	if _, err := bench.Raw.Doc(tombstonePath).Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	bench.Mark(t, req.Ref.Owner, document{"wipe_status": "running"})
	if _, err := store.ReconcileCompletion(t.Context(), guard, claim); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("account erasure fence: %v", err)
	}
	if bench.Exists(t, ledgerPath) {
		t.Fatal("reconciliation recreated an erased ledger row")
	}
}

func TestSummaryLedgerIgnoresRefreshedNotesAndStaleFanout(t *testing.T) {
	stamp := time.Unix(100, 0).UTC()
	job := document{"fanout_status": completed, "go_fanout_sync_revision": int64(1)}
	row := document{
		"status": completed, "sync_content_revision": int64(1), "summary_output_present": true,
		"summary_completed_at": float64(100), "notes_written_at": stamp,
	}
	if revision := summaryLedgerRevision(job, row); revision != 1 {
		t.Fatalf("first summary receipt revision = %d, want 1", revision)
	}
	row["notes_written_at"] = stamp.Add(time.Second)
	if revision := summaryLedgerRevision(job, row); revision != 0 {
		t.Fatalf("notes refresh created a ledger revision %d", revision)
	}
	row["notes_written_at"], row["sync_content_revision"] = stamp, int64(2)
	if revision := summaryLedgerRevision(job, row); revision != 0 {
		t.Fatalf("stale fanout created a ledger revision %d", revision)
	}
}

func TestNoiseLedgerPreservesExistingTerminalOrNewerStage(t *testing.T) {
	now := time.Unix(100, 0).UTC()
	for _, current := range []document{
		{"stage": "sealed", "revision": int64(101)},
		{"stage": "noise", "revision": int64(99), "terminal": true},
		{"stage": "done", "revision": int64(99)},
		{"stage": "failed:provider", "revision": int64(99)},
	} {
		if next := planNoiseLedger(current, "fixture-owner", 100, now, 26*time.Hour); next != nil {
			t.Fatalf("unexpected transition from %+v: %+v", current, next)
		}
	}
}

func TestRichSummaryLedgerSamplesEachTransition(t *testing.T) {
	start := time.Unix(100, 123).UTC()
	noted := time.Unix(101, 900_000).UTC()
	done := noted.Add(13 * time.Microsecond)
	times := []time.Time{noted, done}
	calls := 0
	next := planRichSummaryLedger(document{"stage": "sealed", "end_at": float64(start.Unix())}, "fixture-owner", 7, func() time.Time {
		sample := times[calls]
		calls++
		return sample
	}, 26*time.Hour)
	history := field[[]any](next, "transitions")
	if calls != 2 || len(history) != 2 || next["stage"] != "done" || next["revision"] != int64(8) ||
		next["end_at"] != float64(start.Unix()) || next["expires_at"] != done.Add(26*time.Hour) ||
		field[float64](next, "home_ready_at") >= field[float64](next, "episode_done_at") {
		t.Fatalf("unexpected summary ledger clocks: calls=%d row=%+v", calls, next)
	}
}

func TestFoldedRichSummaryObservesHomeBeforeFanout(t *testing.T) {
	store, bench, req := setup(t)
	store.SyncOnly = true
	store.SummaryLedgerTTL = 26 * time.Hour
	store.StageSyncBind = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, fields map[string]any, version time.Time) error {
		return tx.UpdateAtVersion(ref, fields, version)
	}
	put(t, bench, conversationPath, document{
		"status": completed, "data_protection_level": "standard", "sync_content_revision": int64(1),
		pinAuthorityField: initialPinAuthority(), "finalization_engine": "pending", "finalization_owner_epoch": int64(1),
	})
	intent, err := store.AdmitFoldedSync(t.Context(), queue.AdmittingForTest(t, req.Ref.Owner), req, acceptFoldedReservation)
	if err != nil {
		t.Fatal(err)
	}
	guard := queue.GuardedForTest(t, req.Ref.Owner, intent.JobID)
	claim := finalization.Claim{Intent: intent, Epoch: 1}
	if _, _, beginErr := store.BeginSync(t.Context(), guard, claim); beginErr != nil {
		t.Fatal(beginErr)
	}
	ref, err := conversationRef(req.Ref)
	if err != nil {
		t.Fatal(err)
	}
	fanout, err := store.ApplyAndClaimFanout(t.Context(), guard, claim, true, false, func(tx *docstore.Tx, _ map[string]any) (bool, error) {
		notesAt := store.Clock.Now().UTC()
		return true, tx.Update(ref, document{
			"status": completed, "summary_output_present": true, "notes_written_at": notesAt,
			"summary_completed_at":        float64(notesAt.UnixMicro()) / 1e6,
			"go_sync_inline_fanout_epoch": claim.Epoch, "go_sync_inline_fanout_revision": int64(1),
		})
	})
	if err != nil || !fanout.SummaryLedgerObserved {
		t.Fatalf("Home observation before fanout: %+v, %v", fanout, err)
	}
	doc := bench.Raw.Doc("users/" + req.Ref.Owner + "/pipeline_ledger/" + req.Ref.ID)
	first, err := doc.Get(t.Context())
	if err != nil || first.Data()["stage"] != "done" {
		t.Fatalf("Home accounting did not precede fanout: %v", err)
	}
	if state, finishErr := store.CompleteFanout(t.Context(), guard, claim, false, fanout.SummaryLedgerObserved); finishErr != nil || state != finalization.TerminalComplete {
		t.Fatalf("fanout: %v %v", state, finishErr)
	}
	after, err := doc.Get(t.Context())
	if err != nil || !after.UpdateTime.Equal(first.UpdateTime) {
		t.Fatalf("fanout rewrote Home accounting: %v", err)
	}
}
