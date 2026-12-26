package reviewstore_test

import (
	"maps"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// A change shows nothing of a recording with the pre-pairing mark: not when it names the recording,
// nor when it shows a task or a memory made from it, nor a task that carries the mark itself.
func TestJournalHidesEarlyRecordings(t *testing.T) {
	b := openJournal(t)
	owner := "users/" + journalOwner
	b.seed(t, owner+"/conversations/flag", map[string]any{"pre_pairing_quarantined": true})
	b.seed(t, owner+"/conversations/reason", map[string]any{"home_hidden_reason": "pre_account_untrusted_capture"})
	b.seed(t, owner+"/conversations/later", map[string]any{"title": "x"})
	change := func(id string, refs []any, extra map[string]any) {
		row := map[string]any{"change": map[string]any{
			"change_id": id, "kind": "other", "title": id, "before": "old", "after": "new", "undone": false,
			"created_at": b.now.Format(time.RFC3339), "refs": refs,
		}}
		maps.Copy(row, extra)
		b.row(t, journalOwner, id, b.now, seal(t, row))
	}
	ref := func(kind, id string) []any { return []any{map[string]any{"type": kind, "id": id, "label": id}} }
	for _, id := range []string{"flag", "reason", "later"} {
		b.seed(t, owner+"/action_items/of-"+id, map[string]any{"conversation_id": id})
		change("ref-"+id, ref("conversation", id), nil)
		change("edit-"+id, []any{}, map[string]any{"edits": []any{map[string]any{"collection": "conversations", "document_id": id}}})
		change("speech-"+id, []any{}, map[string]any{"transcript_overlay": map[string]any{"conversation_id": id}})
		change("task-"+id, ref("task", "of-"+id), nil)
		change("memory-"+id, []any{}, map[string]any{"before": map[string]any{"evidence": []any{map[string]any{"conversation_id": id}}}})
	}
	b.seed(t, owner+"/action_items/own", map[string]any{"pre_pairing_quarantined": true})
	change("own", ref("task", "own"), nil)

	page, err := b.store.Changes(t.Context(), apitest.CallForTest(t, journalOwner), "")
	if err != nil {
		t.Fatal(err)
	}
	var shown []string
	for _, row := range page.Changes {
		shown = append(shown, row.ID)
	}
	slices.Sort(shown)
	if want := []string{"edit-later", "memory-later", "ref-later", "speech-later", "task-later"}; !slices.Equal(shown, want) {
		t.Errorf("shown = %v, want %v", shown, want)
	}
}
