package conversations

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestHomeWriteTracksContentInvalidation(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name        string
		fields      map[string]any
		invalidated any
	}{
		{"transcript without structure", map[string]any{"transcript_segments": []any{}}, true},
		{"corrections without structure", map[string]any{"user_corrections": []byte{}}, true},
		{"corrections with structured mask", map[string]any{"user_corrections": []byte{}, "structured.sections": []any{}}, false},
		{"metadata only", map[string]any{"finalization_status": "completed"}, nil},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			writes, err := stageHome(Ref{Owner: "owner", ID: "capture"}, tc.fields)
			if err != nil {
				t.Fatal(err)
			}
			value, exists := tc.fields["home_content_invalidated"]
			if exists != (tc.invalidated != nil) || value != tc.invalidated {
				t.Fatalf("home_content_invalidated = %v, present %v, want %v", value, exists, tc.invalidated)
			}
			if len(writes) != 2 || writes[0].fields["home_dirty"] != true || writes[1].fields["ready"] != false {
				t.Fatalf("incorrect Home receipts: %+v", writes)
			}
		})
	}
}

func TestHomeStagesFirestoreVersionWithFirstSummaryReceipt(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	ref := Ref{Owner: "owner", ID: "capture"}
	guard := queuetest.Guarded(t, ref.Owner, "job")
	path, err := docstore.Doc("users", ref.Owner, "conversations", ref.ID)
	if err != nil {
		t.Fatal(err)
	}
	raw := b.Raw.Doc("users/owner/conversations/capture")
	written, err := raw.Set(t.Context(), map[string]any{
		"finalization_engine": "go", "finalization_job_id": "job", "finalization_revision": int64(2),
		"sync_content_revision": int64(4), finalization.FoldedCustodyField: map[string]any{"status": "leased"},
	})
	if err != nil {
		t.Fatal(err)
	}
	notesAt := time.Unix(2000, 0).UTC()
	fields := map[string]any{
		"go_sync_inline_fanout_epoch": int64(1), "summary_completed_at": float64(2000), "notes_written_at": notesAt,
	}
	if fenceErr := b.Store.Fenced(t.Context(), guard, ref.Owner, func(tx *docstore.Tx) error {
		stageSummaryLedgerSource(tx, path, fields)
		return updateWithHome(tx, ref, path, fields, true, time.Time{})
	}); fenceErr != nil {
		t.Fatal(fenceErr)
	}
	got, err := raw.Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	job := field[map[string]any](got.Data(), finalization.FoldedCustodyField)
	proof := field[map[string]any](job, "summary_ledger_source")
	if proof["source_revision"] != written.UpdateTime.UnixMicro() || proof["sync_content_revision"] != int64(4) ||
		proof["job_id"] != "job" || proof["finalization_revision"] != int64(2) || proof["notes_written_at"] != notesAt {
		t.Fatalf("incorrect summary source proof: %+v", proof)
	}
}

func TestEmptyDiscardLeavesIntakeCountAndTitleProvenanceToTheirWriter(t *testing.T) {
	t.Parallel()
	patch := Finalization{
		Status: new(Completed), Discarded: new(true), Title: new(""),
		Sections:             new([]finalization.NoteSection{}),
		SyncMinimum:          &finalization.NotesMinimum{Discarded: true, Reason: "empty_transcript"},
		SyncSourceProjection: &finalization.SyncSourceProjection{},
	}
	for _, row := range []map[string]any{
		{"status": "completed"},
		{
			"status": "completed", "content_word_units": int64(0),
			"structured": map[string]any{"title": "Intake minimum", "title_provenance": "server_minimum"},
		},
	} {
		fields, refused := finalizationFields(row, patch)
		if refused || fields["discarded"] != true || fields["structured.title"] != "" {
			t.Fatalf("wrong empty discard patch: %v", fields)
		}
		for _, name := range []string{"content_word_units", "structured.title_provenance"} {
			if _, written := fields[name]; written {
				t.Fatalf("discard unexpectedly owns %s: %v", name, fields)
			}
		}
	}
}
