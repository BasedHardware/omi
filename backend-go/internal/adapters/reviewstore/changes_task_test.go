package reviewstore_test

import (
	"maps"
	"slices"
	"testing"
	"time"
)

// Deleting a conversation removes its tasks, so a change must not go on showing their words.
func TestJournalHidesTasksOfDeletedConversations(t *testing.T) {
	b := openJournal(t)
	owner := "users/" + journalOwner
	at := b.now.Format(time.RFC3339)
	// Every row was written at the same time; ids name the tasks it shows.
	retire := func(id string, tasks ...string) {
		var refs []any
		for _, task := range tasks {
			refs = append(refs, map[string]any{"type": "task", "id": task, "label": "Words of " + task})
		}
		b.row(t, journalOwner, id, b.now, seal(t, map[string]any{
			"change": map[string]any{
				"change_id": id, "kind": "other", "title": "Retire task", "edit_kind": "retire_task",
				"before": "Words of " + tasks[0], "after": "", "undone": false, "created_at": at, "refs": refs,
			},
			"edits": []any{map[string]any{"collection": "action_items", "document_id": tasks[0]}},
		}))
	}
	b.seed(t, owner+"/conversations/live", map[string]any{"title": "Still there"})
	b.seed(t, owner+"/action_items/live", map[string]any{"conversation_id": "live"})
	b.seed(t, owner+"/action_items/unstored", map[string]any{"conversation_id": "unstored"}) // Neither stored nor deleted.
	b.seed(t, owner+"/action_items/manual", map[string]any{"description": "typed"})
	b.seed(t, owner+"/action_items/doomed", map[string]any{"conversation_id": "gone", "deleted": true})
	retire("live", "live")
	retire("manual", "manual")
	retire("doomed", "doomed")
	retire("erased", "erased")
	retire("unstored", "unstored")
	retire("merged", "live", "doomed")

	shown := func(reads int64) []string {
		t.Helper()
		_, changes := b.wire(t, reads)
		return slices.Sorted(maps.Keys(changes))
	}
	// Six rows, the account marker, five tasks, three deletion markers, the marks of what is left, the open comparisons, the
	// newest marker and the newest one that is not of a merge.
	const reads = 6 + 1 + 5 + 3 + 1 + 1 + 1 + 1
	all := []string{"doomed", "erased", "live", "manual", "merged", "unstored"}
	if got := shown(reads); !slices.Equal(got, all) {
		t.Errorf("nothing deleted: %v", got)
	}
	b.seed(t, owner+"/deleted_conversations/old", map[string]any{"deleted_at": b.now.Add(-48 * time.Hour)})
	if got := shown(reads); !slices.Equal(got, all) {
		t.Errorf("deleted long before: %v", got)
	}
	b.seed(t, owner+"/deleted_conversations/gone", map[string]any{"deleted_at": b.now.Add(time.Hour)})
	if got, want := shown(reads), []string{"live", "manual"}; !slices.Equal(got, want) {
		t.Errorf("deleted since: %v, want %v", got, want)
	}
}
