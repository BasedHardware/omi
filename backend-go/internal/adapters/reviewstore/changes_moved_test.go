package reviewstore_test

import (
	"fmt"
	"strings"
	"testing"
	"time"
)

// A rebuilt card can put a kept line where a removed one was.
func TestJournalMovedLines(t *testing.T) {
	for _, tc := range []struct {
		sid any
		id  string
	}{{nil, ""}, {"", ""}, {"shared", "shared"}} {
		sid, id := tc.sid, tc.id
		t.Run(fmt.Sprintf("id=%v", sid), func(t *testing.T) {
			b := openJournal(t)
			card := b.card(t, "card", id, id)
			for _, tc := range []struct{ id, kind, before, after string }{
				{"removed", "transcript", "Red kite", "Red balloon"},
				{"part", "transcript", "kite", "balloon"},
				{"speaker", "speaker", "Guest", "Reddy"},
				{"empty", "transcript", " ", "Red"},
				{"kept", "transcript", "Blue sail", "Blue boat"},
				{"term", "spelling", "sail", "Sail"},
			} {
				row := b.correction(t, "card", tc.id, id, 0, tc.before, tc.after)
				overlay := fixtureValue[map[string]any](t, row["transcript_overlay"])
				first := fixtureValue[map[string]any](t, fixtureValue[[]any](t, overlay["corrections"])[0])
				first["segment_id"], first["kind"] = sid, tc.kind
				fixtureValue[map[string]any](t, row["change"])["edit_kind"] = tc.kind
				b.row(t, journalOwner, tc.id, b.now, seal(t, row))
			}
			b.seed(t, journalRoot+"deleted_conversations/card-one", map[string]any{"deleted_at": b.now.Add(time.Minute)})
			card["v3_recording_ids"] = []any{"card-two"}
			card["started_at"] = b.now.Add(10 * time.Second)
			card["transcript_segments"] = []any{
				map[string]any{"id": id, "start": 1, "end": 9, "text": "Blue sail"},
				map[string]any{"id": id, "start": 9, "end": 10, "text": "Blue mast"},
			}
			b.seed(t, journalRoot+"conversations/card", card)
			body := b.answer(t)
			for _, gone := range []string{"Red", "balloon", `"removed"`, `"part"`, `"speaker"`, `"empty"`} {
				if strings.Contains(body, gone) {
					t.Errorf("a correction moved to another line: %s in %s", gone, body)
				}
			}
			if !strings.Contains(body, `"change_id":"kept"`) || !strings.Contains(body, `"change_id":"term"`) {
				t.Errorf("lost a correction that quotes its line: %s", body)
			}
		})
	}
}

func TestJournalPlainLabels(t *testing.T) {
	b := openJournal(t)
	b.card(t, "card", "left", "right")
	b.seed(t, journalRoot+"action_items/task", map[string]any{"conversation_id": "card"})
	for i, id := range []string{"line", "item"} {
		row := b.correction(t, "card", id, "right", 1, "Blue sail", "Blue boat")
		change := fixtureValue[map[string]any](t, row["change"])
		refs := []any{map[string]any{"type": "conversation", "id": "card", "label": "Red kite notes"}}
		if i == 1 {
			delete(row, "transcript_overlay")
			change["edit_kind"] = "close_task"
			refs = append(refs, map[string]any{"type": "task", "id": "task", "label": "Call the supplier"})
		}
		change["refs"] = refs
		b.row(t, journalOwner, id, b.now, seal(t, row))
	}
	if whole := b.answer(t); strings.Count(whole, "Red kite notes") < 2 {
		t.Fatalf("an intact card lost its title: %s", whole)
	}
	b.seed(t, journalRoot+"deleted_conversations/card-one", map[string]any{"deleted_at": b.now})
	body := b.answer(t)
	if strings.Contains(body, "Red") || strings.Count(body, `"label":"Conversation"`) != 2 || !strings.Contains(body, `"label":"Call the supplier"`) {
		t.Errorf("labels: %s", body)
	}
}

func TestJournalSharesTheReadLimit(t *testing.T) {
	b := openJournal(t)
	const pages, perPage = 5, 30
	for i := range perPage {
		b.card(t, fmt.Sprint(i), "a", "b")
	}
	for i := range pages * perPage {
		id := fmt.Sprintf("title-%d", i)
		row := b.correction(t, fmt.Sprint(i%perPage), id, "", 0, "Before", "After")
		delete(row, "transcript_overlay")
		fixtureValue[map[string]any](t, row["change"])["edit_kind"] = "title"
		b.row(t, journalOwner, id, b.now.Add(-time.Duration(i)*time.Minute), seal(t, row))
	}
	b.row(t, journalOwner, "plain", b.now.Add(-24*time.Hour), nil)
	b.seed(t, journalRoot+"deleted_conversations/other", map[string]any{"deleted_at": b.now})
	body := b.answer(t)
	if strings.Contains(body, "title-") || !strings.Contains(body, `"plain"`) {
		t.Errorf("pages past the limit: %s", body)
	}
	// The fence, each page with its lookahead row, the cards and their markers, and the newest deletion. The rest
	// are recordings and their markers.
	fixed := int64(1 + (pages*(perPage+1) + 1) + pages*perPage*2 + 1)
	if got := b.reads.Load() - fixed; got <= 0 || got > 500 {
		t.Errorf("%d recording reads in one request", got)
	}
}
