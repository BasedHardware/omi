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
	b.seed(t, owner+"/action_items/live", map[string]any{"conversation_id": "live"})
	b.seed(t, owner+"/action_items/manual", map[string]any{"description": "typed"})
	b.seed(t, owner+"/action_items/doomed", map[string]any{"conversation_id": "gone", "deleted": true})
	retire("live", "live")
	retire("manual", "manual")
	retire("doomed", "doomed")
	retire("erased", "erased")
	retire("merged", "live", "doomed")

	shown := func(reads int64) []string {
		t.Helper()
		_, changes := b.wire(t, reads)
		return slices.Sorted(maps.Keys(changes))
	}
	// Five rows, the account marker, four tasks, two deletion markers, the marks of what is left and the newest deletion.
	// Neither conversation is stored, so each that is left is looked up again.
	const reads = 5 + 1 + 4 + 2 + 1 + 1 + 2
	all := []string{"doomed", "erased", "live", "manual", "merged"}
	if got := shown(reads); !slices.Equal(got, all) {
		t.Errorf("nothing deleted: %v", got)
	}
	b.seed(t, owner+"/deleted_conversations/old", map[string]any{"deleted_at": b.now.Add(-48 * time.Hour)})
	if got := shown(reads); !slices.Equal(got, all) {
		t.Errorf("deleted long before: %v", got)
	}
	b.seed(t, owner+"/deleted_conversations/gone", map[string]any{"deleted_at": b.now.Add(time.Hour)})
	if got, want := shown(reads-1), []string{"live", "manual"}; !slices.Equal(got, want) {
		t.Errorf("deleted since: %v, want %v", got, want)
	}
}
