package conversations

import (
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
)

func TestEmptySyncDiscardUsesReferenceEmojiForStructuredNotes(t *testing.T) {
	for _, emoji := range []string{"🧠", "🎉"} {
		fields := map[string]any{}
		stageSyncMinimumFields(fields, nil, finalization.NotesMinimum{Discarded: true, Reason: "empty_transcript", Emoji: emoji})
		if fields["structured.emoji"] != emoji {
			t.Fatalf("structured emoji = %v, want %s", fields["structured.emoji"], emoji)
		}
	}
}

func TestOrdinarySyncSummaryReceipts(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 1, 2, 12, 0, 0, 0, time.UTC)
	minimum := &finalization.NotesMinimum{Reason: "content_below_floor"}
	patch := Finalization{SyncNotesWrittenAt: &now, SyncMinimum: minimum}

	minimumFields := map[string]any{}
	stageSyncSummary(minimumFields, nil, patch)
	if due, ok := minimumFields["summary_due_at"]; !ok || due != nil ||
		minimumFields["summary_blocked_reason"] != "content_below_floor" ||
		minimumFields["summary_processing_lease_until"] != int64(0) || minimumFields["summary_output_present"] != false {
		t.Fatalf("minimum did not waive debt: %v", minimumFields)
	}
	if _, ok := minimumFields["terminal_family"]; ok {
		t.Fatal("terminal family stamped when the Python policy is disabled")
	}
	if _, ok := minimumFields["summary_completed_at"]; ok {
		t.Fatal("minimum completed a rich summary")
	}

	discardFields := map[string]any{"discarded": true}
	stageSyncSummary(discardFields, nil, patch)
	if discardFields["summary_discard_receipted"] != true || discardFields["summary_output_present"] != false {
		t.Fatalf("discard did not retire summary debt: %v", discardFields)
	}

	refresh := map[string]any{"structured.overview": "Refreshed notes"}
	stageSyncSummary(refresh, map[string]any{"summary_completed_at": float64(42)}, patch)
	if _, wrote := refresh["summary_completed_at"]; wrote || refresh["summary_output_present"] != true {
		t.Fatalf("refresh changed the first delivery receipt: %v", refresh)
	}
}

func TestGoHeldSummarySettlesMatchingSnapshot(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 1, 2, 12, 0, 0, 0, time.UTC)
	wantSnapshot := map[string]any{"digest": "fixture", "words": int64(18), "speech_seconds": 35.0, "revision": int64(2)}
	for _, tc := range []struct {
		name    string
		current int64
		rich    bool
		discard bool
		commit  bool
	}{
		{"completed", 2, true, false, true},
		{"discarded", 2, false, true, false},
		{"empty output", 2, false, false, false},
		{"newer source", 3, true, false, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			hold := map[string]any{
				"held": false, "pending_since": nil, "last_content_at": 123.0,
				"unprocessed_donor": false, "go_pending_full_snapshot": maps.Clone(wantSnapshot),
			}
			row := map[string]any{"sync_content_revision": tc.current, "sync_processing_hold": hold}
			fields := map[string]any{}
			if tc.rich {
				fields["structured.overview"] = "Generated notes"
			}
			if tc.discard {
				fields["discarded"] = true
			}
			stageSyncSummary(fields, row, Finalization{SyncNotesWrittenAt: &now})
			pending, ok := hold["go_pending_full_snapshot"].(map[string]any)
			if !ok || !maps.Equal(pending, wantSnapshot) {
				t.Fatalf("loaded pending snapshot changed: %v", hold)
			}
			update, wrote := fields["sync_processing_hold"]
			if !tc.rich && !tc.discard {
				if wrote {
					t.Fatalf("unexpected hold update: %v", update)
				}
				return
			}
			got, ok := update.(map[string]any)
			if !ok {
				t.Fatalf("missing or invalid hold update: %v", update)
			}
			want := map[string]any{"held": false, "pending_since": nil, "last_content_at": 123.0, "unprocessed_donor": false}
			if tc.commit {
				fullSnapshot, ok := got["full_snapshot"].(map[string]any)
				if !ok || !maps.Equal(fullSnapshot, wantSnapshot) {
					t.Fatalf("full snapshot = %v, want %v", got["full_snapshot"], wantSnapshot)
				}
				got = maps.Clone(got)
				delete(got, "full_snapshot")
				delete(want, "unprocessed_donor")
				want["late_runs"] = int64(0)
			}
			if !maps.Equal(got, want) {
				t.Fatalf("hold fields = %v, want %v", got, want)
			}
		})
	}
}
