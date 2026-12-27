package reviewstore_test

import (
	"context"
	"errors"
	"fmt"
	"maps"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// Deleting an import removes its conversations without a marker. Older changes stay behind.
func TestJournalHidesChangesOfConversationsGoneWithoutAMarker(t *testing.T) {
	b := openJournal(t)
	b.conversation(t, "live")
	b.seed(t, "users/uid-test-foreign/conversations/gone", map[string]any{"started_at": quotedAt})
	named := func(id string) map[string]map[string]any {
		return map[string]map[string]any{
			"title": {"edits": []any{map[string]any{"collection": "conversations", "document_id": id}}},
			"line":  {"transcript_overlay": map[string]any{"conversation_id": id}},
			"memory-cleanup": {"memory_hygiene": map[string]any{"edit": map[string]any{
				"evidence": []any{"conversations/" + id + "#s1"},
			}}},
			"ref": {"change": map[string]any{
				"change_id": "ref-" + id, "kind": "other", "title": "Journal entry", "created_at": b.now,
				"refs": []any{map[string]any{"type": "conversation", "id": id, "label": "Demo"}},
			}},
		}
	}
	at := b.now
	add := func(id string, fields map[string]any) {
		at = at.Add(-time.Minute)
		b.row(t, journalOwner, id, at, seal(t, fields))
	}
	kinds := slices.Sorted(maps.Keys(named("")))
	var shown []string
	for _, kind := range kinds {
		add(kind+"-gone", named("gone")[kind])
		add(kind+"-live", named("live")[kind])
		shown = append(shown, kind+"-live")
	}
	// The task and the memory are still there, so what these two show is no leftover.
	b.seed(t, "users/"+journalOwner+"/action_items/t1", map[string]any{"conversation_id": "gone"})
	add("task", map[string]any{"edits": []any{map[string]any{"collection": "action_items", "document_id": "t1"}}})
	add("memory", map[string]any{"before": closedMemory("one", "Old fact", "gone")})
	// Ten rows, the account marker, the task, two deletion markers, the row of "live" and the memory.
	// Then "gone" is looked for in a merged conversation: any marker, its row again and three searches.
	page, err := b.page(t, "", 10+1+1+2+1+1+5)
	assertJournalPage(t, page, err, append(shown, "task", "memory"), "")
}

// quote is a change that quotes speech and does not name the conversation.
func quote(id string, at time.Time, title string, date any) map[string]any {
	return map[string]any{"change": map[string]any{
		"change_id": id, "kind": "other", "title": "Cleanup", "reason": "Secret reason", "edit_kind": "spelling",
		"before": "Jon", "after": "John", "refs": []any{}, "created_at": at.Format(time.RFC3339),
		"context": map[string]any{
			"conversation_title": title, "conversation_date": date, "main_index": 0,
			"segments": []any{map[string]any{"text": "Secret Jon speech", "speaker_label": "You", "is_user": true}},
		},
	}}
}

func TestJournalShowsAnUnnamedQuoteOnlyWhileItsConversationIsThere(t *testing.T) {
	const at = "2026-12-01T09:00:00Z"
	type rows = map[string]map[string]any
	precise := quotedAt.Add(123456 * time.Microsecond)
	there := quotedRow(nil)
	unstarted := map[string]any{"created_at": quotedAt, "user_title": "Secret title"}
	for _, tc := range []struct {
		name  string
		rows  rows
		date  any
		reads int64
		shown bool
	}{
		{"there", rows{"one": there}, at, 1, true},
		{"there, in another zone", rows{"one": there}, "2026-12-01T10:00:00+01:00", 1, true},
		{"there, to the microsecond", rows{"one": quotedRow(map[string]any{"started_at": precise})}, "2026-12-01T09:00:00.123456+00:00", 1, true},
		{"there, with this correction in its title", rows{"one": quotedRow(map[string]any{"user_title": "Secret Johntitle"})}, at, 1, true},
		{"there, beside another one", rows{"one": there, "two": quotedRow(map[string]any{"user_title": "Other"})}, at, 2, true},
		{"there, without a start", rows{"one": unstarted}, at, 1 + 1, true},
		{"gone", nil, at, 1 + 1, false},
		{"another start", rows{"one": quotedRow(map[string]any{"started_at": precise})}, at, 1 + 1, false},
		{"another title", rows{"one": quotedRow(map[string]any{"user_title": "Other"})}, at, 1, false},
		{"another one was only created then", rows{"one": quotedRow(map[string]any{"started_at": precise, "created_at": quotedAt})}, at, 1 + 1, false},
		{"two of the same start and title", rows{"one": there, "two": there}, at, 2, false},
		{"being deleted", rows{"one": quotedRow(map[string]any{"deleted": true})}, at, 1, false},
		{"locked", rows{"one": quotedRow(map[string]any{"is_locked": true})}, at, 1, false},
		{"set aside", rows{"one": quotedRow(map[string]any{"pre_pairing_quarantined": true})}, at, 1, false},
		{"set aside, by its reason", rows{"one": quotedRow(map[string]any{"home_hidden_reason": "pre_account_untrusted_capture"})}, at, 1, false},
		{"quote without a date", rows{"one": there}, nil, 0, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			b := openJournal(t)
			b.seed(t, "users/uid-test-foreign/conversations/one", there)
			for id, row := range tc.rows {
				b.seed(t, "users/"+journalOwner+"/conversations/"+id, row)
			}
			for i, id := range []string{"first", "second"} {
				title := "Secret title"
				if strings.Contains(tc.name, "correction") {
					title = "Secret Jontitle"
				}
				b.row(t, journalOwner, id, b.now.Add(-time.Duration(i)*time.Minute), seal(t, quote(id, b.now, title, tc.date)))
			}
			// Two rows, the account marker, the newest deletion, and the searches for both quotes at once.
			body, changes := b.wire(t, 2+1+1+tc.reads)
			if len(changes) != 2 || strings.Contains(body, "Secret") != tc.shown || !strings.Contains(body, "John") {
				t.Errorf("answer = %s, want the quotes: %v", body, tc.shown)
			}
		})
	}
}

// Every change here names "a". Its words can live on in another conversation, and its ID in another import.
func TestJournalFollowsTheConversationThatAChangeNames(t *testing.T) {
	type rows = map[string]map[string]any
	moved := map[string]any{"deleted": true, "sync_merged_into": "b"}
	listed := map[string]any{"external_data": map[string]any{"merge_metadata": map[string]any{"source_conversation_ids": []any{"a"}}}}
	for _, tc := range []struct {
		name    string
		rows    rows
		deleted string
		early   bool // The change is older than the row.
		shown   bool
	}{
		{"merged", rows{"a": moved, "b": {}}, "", false, true},
		{"merged into a deleted one", rows{"a": moved}, "b", false, false},
		{"merged into one set aside", rows{"a": moved, "b": {"pre_pairing_quarantined": true}}, "", false, false},
		{"merged in a circle", rows{"a": moved, "b": {"deleted": true, "sync_merged_into": "a"}}, "", false, false},
		{"merged by hand", rows{"b": listed}, "", false, true},
		{"being deleted", rows{"a": {"deleted": true}}, "", false, false},
		{"an import", rows{"a": {"imported": true}}, "", false, true},
		{"imported again", rows{"a": {"imported": true}}, "", true, false},
		{"copied to another database", rows{"a": {}}, "", true, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			b := openJournal(t)
			for id, row := range tc.rows {
				b.seed(t, "users/"+journalOwner+"/conversations/"+id, row)
			}
			if tc.deleted != "" {
				b.seed(t, "users/"+journalOwner+"/deleted_conversations/"+tc.deleted, map[string]any{"deleted_at": b.now})
			}
			at := time.Now().Add(time.Hour)
			if tc.early {
				at = b.now
			}
			b.row(t, journalOwner, "change", at, map[string]any{"edits": []any{map[string]any{"collection": "conversations", "document_id": "a"}}})
			page, err := b.store.Changes(t.Context(), apitest.CallForTest(t, journalOwner), "")
			if err != nil || (len(page.Changes) == 1) != tc.shown {
				t.Errorf("page = %+v, err = %v; want the change: %v", page, err, tc.shown)
			}
		})
	}
}

func TestJournalAsksForARetryWhenTheQuotedConversationCannotBeRead(t *testing.T) {
	b := openJournal(t)
	b.conversation(t, "one")
	b.row(t, journalOwner, "first", b.now, seal(t, quote("first", b.now, "Secret title", "2026-12-01T09:00:00Z")))
	ctx, cancel := context.WithCancel(t.Context())
	b.after["users/deleted_conversations"] = cancel
	page, err := b.store.Changes(ctx, apitest.CallForTest(t, journalOwner), "")
	refusal, refused := errors.AsType[*apix.Error](err)
	if ctx.Err() == nil || !refused || refusal.Status != 503 || page.Changes != nil {
		t.Errorf("page = %+v, err = %v; want a retryable 503", page, err)
	}
}

func TestJournalLeavesOutADamagedRow(t *testing.T) {
	unreadable := map[string]any{"transcript_overlay": map[string]any{"review_encrypted_v1": "damaged"}}
	invalid := map[string]any{"change": map[string]any{"change_id": "damaged", "title": "Journal entry"}}
	hidden := map[string]any{"phase": "undo"}
	misplaced := map[string]any{"change": map[string]any{"change_id": "another", "title": "Journal entry"}}
	for _, tc := range []struct {
		name   string
		count  int
		rows   map[int]map[string]any
		reads  int64
		shown  []int // The first and the last row of the page.
		cursor string
	}{
		{"among others", 3, map[int]map[string]any{0: unreadable, 1: invalid}, 4, []int{2, 2}, ""},
		{"behind a full page", 32, map[int]map[string]any{30: unreadable}, 32, []int{0, 29}, "29"},
		// The page ends at the last row that can be read, so the next one starts there.
		{"at the end of a full page", 32, map[int]map[string]any{28: unreadable, 29: unreadable}, 32, []int{0, 27}, "27"},
		// Under a wrong ID it could be neither undone nor continued from.
		{"with the ID of another one at the end", 32, map[int]map[string]any{29: misplaced}, 32, []int{0, 28}, "28"},
		{"with only hidden ones", 2, map[int]map[string]any{0: hidden, 1: unreadable}, 3, nil, ""},
		{"alone", 1, map[int]map[string]any{0: invalid}, 2, nil, ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			b := openJournal(t)
			for i := range tc.count {
				b.row(t, journalOwner, fmt.Sprint(i), b.now.Add(-time.Duration(i)*time.Minute), tc.rows[i])
			}
			page, err := b.page(t, "", tc.reads)
			if tc.shown == nil {
				assertJournalError(t, err, 500)
				return
			}
			var want []string
			for i := tc.shown[0]; i <= tc.shown[1]; i++ {
				want = append(want, fmt.Sprint(i))
			}
			assertJournalPage(t, page, err, want, tc.cursor)
		})
	}
}

func TestJournalReadsPastAPageOfDamagedRows(t *testing.T) {
	b := openJournal(t)
	for i := range 33 {
		var fields map[string]any
		if i < 31 {
			fields = map[string]any{"transcript_overlay": map[string]any{"review_encrypted_v1": "damaged"}}
		}
		b.row(t, journalOwner, fmt.Sprint(i), b.now.Add(-time.Duration(i)*time.Minute), fields)
	}
	page, err := b.page(t, "", 31+1+3)
	assertJournalPage(t, page, err, []string{"31", "32"}, "")
	// The first page was shown, so a damaged rest is only its end.
	b.row(t, journalOwner, "32", b.now.Add(-32*time.Minute), map[string]any{"change": map[string]any{"review_encrypted_v1": "damaged"}})
	page, err = b.page(t, "31", 3)
	assertJournalPage(t, page, err, nil, "")
}
