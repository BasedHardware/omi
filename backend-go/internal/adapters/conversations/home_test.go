package conversations

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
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
