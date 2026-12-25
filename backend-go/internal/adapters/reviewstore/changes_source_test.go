package reviewstore_test

import (
	"encoding/json"
	"maps"
	"slices"
	"strings"
	"testing"
	"time"
)

// wire returns the first page as the client receives it: all of it, and one JSON object per change.
func (b journalBench) wire(t *testing.T, reads int64) (body string, changes map[string]string) {
	t.Helper()
	page, err := b.page(t, "", reads)
	if err != nil {
		t.Fatal(err)
	}
	changes = make(map[string]string)
	for _, change := range page.Changes {
		row, err := json.Marshal(change)
		if err != nil {
			t.Fatal(err)
		}
		changes[change.ID] = string(row)
		body += string(row) + "\n"
	}
	return body, changes
}

func sameJSON(t *testing.T, got, want string) {
	t.Helper()
	// Go writes the keys of a map in order, so equal objects become equal text.
	var texts [2]string
	for i, raw := range []string{got, want} {
		var value any
		if err := json.Unmarshal([]byte(raw), &value); err != nil {
			t.Fatal(err)
		}
		sorted, err := json.Marshal(value)
		if err != nil {
			t.Fatal(err)
		}
		texts[i] = string(sorted)
	}
	if texts[0] != texts[1] {
		t.Errorf("answer = %s\nwant %s", texts[0], texts[1])
	}
}

// closedMemory is one memory as database/review_memory_hygiene.py stores it before a cleanup.
func closedMemory(id, text string, conversations ...string) map[string]any {
	var evidence []any
	for _, conversation := range conversations {
		evidence = append(evidence, map[string]any{
			"evidence_id": "ev-" + conversation, "source_type": "conversation", "source_id": conversation,
			"conversation_id": conversation, "quote_refs": []any{},
		})
	}
	return map[string]any{"memory_id": id, "content": text, "status": "active", "evidence": evidence}
}

func TestJournalHidesMemoryCleanupsFromDeletedConversations(t *testing.T) {
	b := openJournal(t)
	b.seed(t, "users/"+journalOwner+"/deleted_conversations/gone", map[string]any{"deleted_at": b.now})
	b.seed(t, "users/"+journalOwner+"/deleted_conversations/gone-too", map[string]any{"deleted_at": b.now})
	at := b.now.Format(time.RFC3339)
	// Every cleanup targets the memory "one"; stored holds the other memories it kept.
	cleanup := func(id, kind, other string, one, stored map[string]any) {
		edit := map[string]any{
			"kind": kind, "target": "memory_items/one", "other": other, "before": "", "after": "",
			"effective_from": "", "reason": "Newer fact", "evidence": []any{"memory_items/witness"},
		}
		before := map[string]any{"one": one}
		maps.Copy(before, stored)
		b.row(t, journalOwner, id, b.now, seal(t, map[string]any{
			"change": map[string]any{
				"change_id": id, "kind": "other", "title": "Memory cleanup", "reason": "Newer fact", "snippet": nil,
				"edit_kind": kind, "before": one["content"], "after": "", "context": nil, "undone": false, "created_at": at,
				"refs": []any{map[string]any{"type": "memory", "id": "one", "label": one["content"]}},
			},
			"memory_hygiene": map[string]any{"edit": edit, "before": before, "after": map[string]any{}, "graphs": map[string]any{}},
		}))
	}
	cleanup("retire-gone", "retire_memory", "", closedMemory("one", "Secret retired", "gone", "gone-too"), nil)
	cleanup("retire-mixed", "retire_memory", "", closedMemory("one", "Half retired", "gone", "live"), nil)
	cleanup("retire-live", "retire_memory", "", closedMemory("one", "Plain retired", "live"), nil)
	// The live source of the replacement says nothing about the memory it replaced.
	cleanup("supersede-gone", "supersede_memory", "memory_items/two", closedMemory("one", "Secret superseded", "gone"), map[string]any{
		"two": closedMemory("two", "Newer", "live"),
	})
	cleanup("supersede-live", "supersede_memory", "memory_items/two", closedMemory("one", "Plain superseded", "live"), map[string]any{
		"two": closedMemory("two", "Newer", "live"),
	})
	// A merge and a rewrite reserve the ID of the memory they create.
	cleanup("supersede-text-gone", "supersede_memory", "", closedMemory("one", "Secret rewritten", "gone"), map[string]any{
		"mem_new": nil,
	})
	cleanup("merge-gone", "merge_memories", "memory_items/two", closedMemory("one", "Secret merged", "gone"), map[string]any{
		"two": closedMemory("two", "Secret twin", "gone-too"), "mem_new": nil,
	})
	cleanup("merge-mixed", "merge_memories", "memory_items/two", closedMemory("one", "Half merged", "gone"), map[string]any{
		"two": closedMemory("two", "Plain twin", "live"), "mem_new": nil,
	})

	// Eight rows, the account marker and three conversations.
	body, changes := b.wire(t, 8+1+3)
	if strings.Contains(body, "Secret") {
		t.Errorf("a deleted conversation came back: %s", body)
	}
	got := slices.Sorted(maps.Keys(changes))
	if want := []string{"merge-mixed", "retire-live", "retire-mixed", "supersede-live"}; !slices.Equal(got, want) {
		t.Errorf("shown = %v, want %v", got, want)
	}
	sameJSON(t, changes["retire-live"], `{
		"change_id": "retire-live", "kind": "other", "title": "Memory cleanup", "reason": "Newer fact", "snippet": null,
		"edit_kind": "retire_memory", "before": "Plain retired", "after": "", "context": null, "undone": false,
		"refs": [{"type": "memory", "id": "one", "label": "Plain retired"}], "created_at": "2026-12-11T08:00:00Z",
		"diff": {"field": "content", "before": "Plain retired", "occurrences": 1, "target_label": "Plain retired",
			"group_key": "content|plain retired|"}
	}`)
}

func TestJournalLeavesOutSpeechFromAnUnnamedConversation(t *testing.T) {
	b := openJournal(t)
	at := b.now.Format(time.RFC3339)
	change := func(id, kind, before, after string, refs ...any) map[string]any {
		return map[string]any{
			"change_id": id, "kind": "other", "title": "Cleanup", "reason": "Secret reason", "snippet": nil, "edit_kind": kind,
			"before": before, "after": after, "refs": append([]any{}, refs...), "undone": false, "created_at": at,
			"context": map[string]any{
				"conversation_title": "Secret title", "conversation_date": "2026-12-01T09:00:00Z", "main_index": 1,
				"segments": []any{
					map[string]any{"text": "Secret before", "speaker_label": "Ana", "is_user": false},
					map[string]any{"text": "Secret Jon speech", "speaker_label": "You", "is_user": true},
				},
				"quote_start": 7, "quote_end": 10,
			},
		}
	}
	edit := func(collection, id, field, before, after string) []any {
		state := func(value string) map[string]any {
			return map[string]any{field: map[string]any{"present": true, "value": value}}
		}
		return []any{map[string]any{"collection": collection, "document_id": id, "before": state(before), "after": state(after)}}
	}
	task := map[string]any{"type": "task", "id": "t1", "label": "Call the supplier"}
	person := map[string]any{"type": "person", "id": "p1", "label": "Jon"}
	conversation := map[string]any{"type": "conversation", "id": "live", "label": "Conversation"}
	unquoted := change("unquoted", "retire_task", "Call the supplier", "", task)
	unquoted["context"], unquoted["reason"] = nil, "Done already"
	rows := []struct {
		id     string
		fields map[string]any
	}{
		{"named", map[string]any{
			"change": change("named", "spelling", "Jon", "John", conversation), "edits": edit("conversations", "live", "language", "", ""),
		}},
		{"task", map[string]any{
			"change": change("task", "retire_task", "Call the supplier", "", task),
			"edits":  edit("action_items", "t1", "status", "active", "cancelled"),
		}},
		{"person", map[string]any{
			"change": change("person", "dismiss_person", "Jon", "", person), "edits": edit("people", "p1", "subtitle", "", ""),
		}},
		{"person-name", map[string]any{
			"change": change("person-name", "spelling", "Jon", "John"), "edits": edit("people", "p1", "name", "Jon", "John"),
		}},
		// The sources of the memory are known, but not whether the speech is from one of them.
		{"memory", map[string]any{
			"change": change("memory", "memory", "Old fact", "New fact"), "before": closedMemory("one", "Old fact", "live"),
			"memory_edit": map[string]any{"memory_id": "one", "content": "New fact"},
		}},
		{"invalid", map[string]any{"change": change("invalid", "spelling", "Jon", "John", map[string]any{
			"type": "conversation", "id": "a/b", "label": "Conversation",
		})}},
		{"unquoted", map[string]any{"change": unquoted}},
	}
	for i, row := range rows {
		b.row(t, journalOwner, row.id, b.now.Add(-time.Duration(i)*time.Minute), seal(t, row.fields))
	}
	stored := func() string {
		docs, err := b.raw.Raw.Collection("users/" + journalOwner + "/review_changes").Documents(t.Context()).GetAll()
		if err != nil {
			t.Fatal(err)
		}
		all := make(map[string]any, len(docs))
		for _, doc := range docs {
			all[doc.Ref.ID] = []any{doc.UpdateTime, doc.Data()}
		}
		text, err := json.Marshal(all)
		if err != nil || len(all) != len(rows) {
			t.Fatalf("%d stored rows, err %v", len(all), err)
		}
		return string(text)
	}
	before := stored()

	// Seven rows, the account marker and one conversation. wire also asserts zero writes.
	_, changes := b.wire(t, 7+1+1)
	if stored() != before {
		t.Error("the read changed the journal")
	}
	sameJSON(t, changes["named"], `{
		"change_id": "named", "kind": "other", "title": "Cleanup", "reason": "Secret reason", "snippet": null,
		"edit_kind": "spelling", "before": "Jon", "after": "John", "undone": false, "created_at": "2026-12-11T08:00:00Z",
		"refs": [{"type": "conversation", "id": "live", "label": "Conversation"}],
		"context": {
			"conversation_title": "Secret title", "conversation_date": "2026-12-01T09:00:00Z", "main_index": 1,
			"segments": [
				{"text": "Secret before", "speaker_label": "Ana", "is_user": false},
				{"text": "Secret Jon speech", "speaker_label": "You", "is_user": true}
			],
			"quote_start": 7, "quote_end": 10
		},
		"diff": {
			"field": "transcript", "before": "Jon", "after": "John", "occurrences": 1, "context_before": "Secret ",
			"context_after": " speech", "target_label": "Conversation", "source_title": "Secret title",
			"source_started_at": "2026-12-01T09:00:00Z", "group_key": "transcript|jon|john"
		}
	}`)
	sameJSON(t, changes["task"], `{
		"change_id": "task", "kind": "other", "title": "Cleanup", "reason": null, "snippet": null, "edit_kind": "retire_task",
		"before": "Call the supplier", "after": "", "context": null, "undone": false, "created_at": "2026-12-11T08:00:00Z",
		"refs": [{"type": "task", "id": "t1", "label": "Call the supplier"}],
		"diff": {
			"field": "status", "before": "active", "after": "cancelled", "occurrences": 1,
			"target_label": "Call the supplier", "group_key": "status|active|cancelled"
		}
	}`)
	for id, want := range map[string]string{"person": "Jon", "person-name": "Jon", "memory": "Old fact", "invalid": "Jon", "unquoted": "Done already"} {
		if row := changes[id]; strings.Contains(row, "Secret") || strings.Contains(row, "2026-12-01") || !strings.Contains(row, want) {
			t.Errorf("%s = %s", id, row)
		}
	}
}
