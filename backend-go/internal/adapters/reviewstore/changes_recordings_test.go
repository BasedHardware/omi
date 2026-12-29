package reviewstore_test

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

const journalRoot = "users/" + journalOwner + "/"

func (b journalBench) card(t *testing.T, cid, first, second string) map[string]any {
	t.Helper()
	at := func(seconds int) time.Time { return b.now.Add(time.Duration(seconds) * time.Second) }
	ids := []string{cid + "-one", cid + "-two"}
	for i, id := range ids {
		start, end := at(i*10), at(i*10+10)
		b.seed(t, journalRoot+"conversations/"+id, map[string]any{
			"recording": true, "started_at": start, "finished_at": end,
			"claims": []any{map[string]any{"conversation_id": cid, "start": start, "end": end}},
		})
	}
	card := map[string]any{"id": cid, "v3_derived": true, "v3_recording_ids": ids, "started_at": at(0), "finished_at": at(20),
		"transcript_segments": []any{
			map[string]any{"id": first, "start": 1, "end": 9, "text": "Red kite"},
			map[string]any{"id": second, "start": 11, "end": 19, "text": "Blue sail"},
		},
	}
	b.seed(t, journalRoot+"conversations/"+cid, card)
	return card
}

func (b journalBench) correction(t *testing.T, cid, id, sid string, index int, before, after string) map[string]any {
	t.Helper()
	change := map[string]any{"change_id": id, "created_at": b.now, "title": "Edited", "kind": "other", "edit_kind": "transcript",
		"before": before, "after": after, "refs": []any{map[string]any{"type": "conversation", "id": cid, "label": "Card"}},
		"reason": "Red kite", "snippet": "Red kite", "diff": map[string]any{"before": "Red kite"},
		"context": map[string]any{"conversation_title": "Card", "main_index": 0, "segments": []any{map[string]any{"text": "Red kite"}}},
	}
	return map[string]any{"change": change, "transcript_overlay": map[string]any{"conversation_id": cid, "corrections": []any{
		map[string]any{"kind": "transcript", "segment_id": sid, "segment_index": index, "start": 1 + 10*index, "before": before, "after": after},
	}}}
}

func TestJournalRecordingSelection(t *testing.T) {
	b := openJournal(t)
	b.card(t, "card", "left", "right")
	b.row(t, journalOwner, "old", b.now, seal(t, b.correction(t, "card", "old", "left", 0, "Red kite", "Red balloon")))
	b.row(t, journalOwner, "kept", b.now, seal(t, b.correction(t, "card", "kept", "right", 1, "Blue sail", "Blue boat")))
	b.seed(t, journalRoot+"deleted_conversations/card-one", map[string]any{"deleted_at": b.now})
	page, err := b.store.Changes(t.Context(), apitest.CallForTest(t, journalOwner), "")
	body, marshalErr := json.Marshal(page)
	if marshalErr != nil || strings.Contains(string(body), "Red") {
		t.Errorf("unexpected words on wire: %s (%v)", body, marshalErr)
	}
	assertJournalPage(t, page, err, []string{"kept"}, "")
}

func (b journalBench) answer(t *testing.T) string {
	t.Helper()
	page, err := b.store.Changes(t.Context(), apitest.CallForTest(t, journalOwner), "")
	if err != nil {
		t.Fatal(err)
	}
	encoded, err := json.Marshal(page)
	if err != nil {
		t.Fatal(err)
	}
	return string(encoded)
}

func TestJournalRecordingAnchors(t *testing.T) {
	for _, sid := range []string{"", "shared"} {
		t.Run("id="+sid, func(t *testing.T) {
			b := openJournal(t)
			b.card(t, "card", sid, sid)
			for _, tc := range []struct {
				id, kind, before, after string
				index                   int
			}{
				{"removed", "transcript", "Red kite", "Red balloon", 0},
				{"first", "transcript", "Blue sail", "Blue boat", 1},
				{"second", "transcript", "Blue boat", "Blue raft", 1},
				{"term", "spelling", "raft", "Raft", 1},
				{"shifted", "transcript", "Red kite", "Red balloon", 1},
				{"multiple", "transcript", "Blue boat", "Blue raft", 1},
			} {
				row := b.correction(t, "card", tc.id, sid, tc.index, tc.before, tc.after)
				overlay := fixtureValue[map[string]any](t, row["transcript_overlay"])
				corrections := fixtureValue[[]any](t, overlay["corrections"])
				first := fixtureValue[map[string]any](t, corrections[0])
				change := fixtureValue[map[string]any](t, row["change"])
				change["edit_kind"] = tc.kind
				first["kind"] = tc.kind
				if tc.id == "shifted" {
					first["start"] = 1
				}
				if tc.id == "multiple" {
					overlay["corrections"] = append(corrections, map[string]any{"segment_index": 0, "start": 1, "segment_id": sid, "undone": true})
				}
				b.row(t, journalOwner, tc.id, b.now, seal(t, row))
			}
			// Compare with the original projection of the same rows on a non-recording card.
			ref := b.answer(t)
			b.seed(t, journalRoot+"conversations/card", map[string]any{"id": "card"})
			if ref != b.answer(t) || !strings.Contains(ref, "Red kite") {
				t.Fatal("intact projection changed")
			}
			b.card(t, "card", sid, sid)
			b.seed(t, journalRoot+"deleted_conversations/card-one", map[string]any{"deleted_at": b.now.Add(-48 * time.Hour)})
			body := b.answer(t)
			if strings.Contains(body, "Red") || strings.Contains(body, "multiple") || strings.Contains(body, "shifted") || strings.Contains(body, "removed") {
				t.Error("a missing, ambiguous or undone target survived")
			}
			for _, piece := range []string{`"change_id":"first"`, `"change_id":"second"`, `"before":"Blue boat"`, `"change_id":"term"`, `"after":"Raft"`} {
				if !strings.Contains(body, piece) {
					t.Errorf("lost %s", piece)
				}
			}
		})
	}
}

func TestJournalRecordingRebuilt(t *testing.T) {
	b := openJournal(t)
	card := b.card(t, "card", "a", "b")
	b.row(t, journalOwner, "old", b.now, seal(t, b.correction(t, "card", "old", "a", 0, "Red kite", "Red balloon")))
	b.seed(t, journalRoot+"deleted_conversations/card-one", map[string]any{"deleted_at": b.now.Add(time.Minute)})
	card["v3_recording_ids"] = []any{"card-two"}
	card["started_at"] = b.now.Add(10 * time.Second)
	card["transcript_segments"] = []any{map[string]any{"id": "b", "start": 1, "end": 9, "text": "Blue sail"}}
	b.seed(t, journalRoot+"conversations/card", card)
	if body := b.answer(t); strings.Contains(body, "old") {
		t.Error("rebuild restored an old change")
	}
}

func TestJournalRecordingDerivedText(t *testing.T) {
	b := openJournal(t)
	b.card(t, "card", "a", "b")
	for _, kind := range []string{"title", "overview", "vocabulary", "spelling"} {
		row := b.correction(t, "card", kind, "", 0, "Red kite", "Red balloon")
		delete(row, "transcript_overlay")
		change := fixtureValue[map[string]any](t, row["change"])
		change["edit_kind"] = kind
		if kind == "title" {
			change["kind"] = "title_conversation"
		}
		if kind == "vocabulary" {
			change["title"] = "Add vocabulary: Red kite"
		}
		b.row(t, journalOwner, kind, b.now, seal(t, row))
	}
	b.seed(t, journalRoot+"deleted_conversations/card-one", map[string]any{"deleted_at": b.now})
	page, err := b.store.Changes(t.Context(), apitest.CallForTest(t, journalOwner), "")
	assertJournalPage(t, page, err, nil, "")
}

func TestJournalRecordingIndependent(t *testing.T) {
	b := openJournal(t)
	b.card(t, "card", "a", "b")
	b.seed(t, journalRoot+"deleted_conversations/card-one", map[string]any{"deleted_at": b.now})
	for _, tc := range []struct{ kind, edit, collection string }{{"memory", "memory", "memory_items"}, {"person", "name", "people"}, {"task", "close_task", "action_items"}} {
		for _, state := range []string{"live", "hidden", "gone"} {
			id := tc.kind + "-" + state
			row := b.correction(t, "card", id, "", 0, "Old value", "New value")
			delete(row, "transcript_overlay")
			change := fixtureValue[map[string]any](t, row["change"])
			change["edit_kind"] = tc.edit
			refs := fixtureValue[[]any](t, change["refs"])
			change["refs"] = append(refs, map[string]any{"type": tc.kind, "id": id, "label": "Item"})
			b.row(t, journalOwner, id, b.now, seal(t, row))
			if state != "gone" {
				b.seed(t, journalRoot+tc.collection+"/"+id, map[string]any{"hidden": state == "hidden", "status": "active"})
			}
		}
	}
	body := b.answer(t)
	for _, id := range []string{"person-live", "task-live", "memory-live", "New value"} {
		if !strings.Contains(body, id) {
			t.Errorf("missing %s", id)
		}
	}
	for _, fragment := range []string{"Red", "-hidden", "-gone", `"diff":`} {
		if strings.Contains(body, fragment) {
			t.Errorf("unexpected %s", fragment)
		}
	}
}

func TestJournalRecordingUnnamed(t *testing.T) {
	b := openJournal(t)
	row := b.correction(t, "", "person", "", 0, "A", "B")
	delete(row, "transcript_overlay")
	change := fixtureValue[map[string]any](t, row["change"])
	change["edit_kind"], change["kind"], change["refs"] = "name", "update_person", []any{map[string]any{"type": "person", "id": "person", "label": "A"}}
	b.seed(t, journalRoot+"people/person", map[string]any{"name": "B"})
	delete(change, "diff")
	b.row(t, journalOwner, "person", b.now, seal(t, row))
	if !strings.Contains(b.answer(t), `"snippet":"Red kite"`) {
		t.Fatal("missing snippet before deletion")
	}
	b.seed(t, journalRoot+"deleted_conversations/other", map[string]any{"deleted_at": b.now.Add(-24 * time.Hour)})
	if body := b.answer(t); !strings.Contains(body, "person") || strings.Contains(body, "Red") {
		t.Error("unnamed snippet did not follow context")
	}
}

func TestJournalRecordingReads(t *testing.T) {
	for _, n := range []int{1, 30} {
		t.Run(fmt.Sprint(n), func(t *testing.T) {
			b := openJournal(t)
			for i := range n {
				cid := fmt.Sprint(i)
				b.card(t, cid, "a", "b")
				b.row(t, journalOwner, cid, b.now, seal(t, b.correction(t, cid, cid, "b", 1, "Blue sail", "Blue boat")))
			}
			// Owner fence, journal, card markers, cards, two recordings with their markers, newest deletion.
			page, err := b.page(t, "", int64(1+n*7+1))
			if err != nil || len(page.Changes) != n {
				t.Fatalf("changes %d, err %v", len(page.Changes), err)
			}
		})
	}
}

func TestJournalRecordingMissing(t *testing.T) {
	b := openJournal(t)
	b.card(t, "card", "a", "b")
	b.row(t, journalOwner, "old", b.now, seal(t, b.correction(t, "card", "old", "a", 0, "Red kite", "Red balloon")))
	before := b.answer(t)
	if _, err := b.raw.Raw.Doc(journalRoot + "conversations/card-one").Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	if before != b.answer(t) || !strings.Contains(before, "Red kite") {
		t.Error("missing source without deletion changed owner text")
	}
}

func TestJournalRecordingPages(t *testing.T) {
	b := openJournal(t)
	b.card(t, "card", "a", "b")
	b.seed(t, journalRoot+"deleted_conversations/card-one", map[string]any{"deleted_at": b.now})
	for i := range 30 {
		id := fmt.Sprint(i)
		b.row(t, journalOwner, id, b.now.Add(-time.Duration(i)*time.Minute), seal(t, b.correction(t, "card", id, "a", 0, "Red kite", "Red balloon")))
	}
	b.row(t, journalOwner, "next", b.now.Add(-time.Hour), nil)
	page, err := b.store.Changes(t.Context(), apitest.CallForTest(t, journalOwner), "")
	if err != nil || len(page.Changes) != 1 || page.Changes[0].ID != "next" || page.NextCursor != nil {
		t.Fatalf("did not resume at next page, got %d changes, err %v", len(page.Changes), err)
	}
	if n := b.reads.Load(); n != 1+31+2+4+1+1 {
		t.Errorf("%d reads across pages", n)
	}
}

func TestJournalRecordingUnread(t *testing.T) {
	b := openJournal(t)
	b.card(t, "card", "a", "b")
	b.row(t, journalOwner, "old", b.now, seal(t, b.correction(t, "card", "old", "a", 0, "Red kite", "Red balloon")))
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	var reads atomic.Int64
	b.after["users/conversations"] = func() {
		if reads.Add(1) == 2 {
			cancel()
		}
	}
	page, err := b.store.Changes(ctx, apitest.CallForTest(t, journalOwner), "")
	assertJournalError(t, err, 503)
	if page.Changes != nil || b.writes.Load() != 0 {
		t.Error("failed check returned or wrote changes")
	}
	retry, retryErr := b.page(t, "", 9)
	assertJournalPage(t, retry, retryErr, []string{"old"}, "")
}

func TestJournalRecordingSharedSources(t *testing.T) {
	b := openJournal(t)
	card := b.card(t, "left", "a", "b")
	card["id"] = "right"
	b.seed(t, journalRoot+"conversations/right", card)
	for i, suffix := range []string{"-one", "-two"} {
		start := b.now.Add(time.Duration(10*i) * time.Second)
		end := start.Add(10 * time.Second)
		claims := []any{
			map[string]any{"conversation_id": "left", "start": start, "end": end},
			map[string]any{"conversation_id": "right", "start": start, "end": end},
			map[string]any{"conversation_id": "neighbor", "start": start, "end": end},
		}
		b.seed(t, journalRoot+"conversations/left"+suffix, map[string]any{"recording": true, "started_at": start, "finished_at": end, "claims": claims})
	}
	for _, cid := range []string{"left", "right"} {
		b.row(t, journalOwner, cid, b.now, seal(t, b.correction(t, cid, cid, "a", 0, "Red kite", "Red balloon")))
	}
	// Fence, two journal rows, two parents and their markers, two shared
	// recordings and their markers, one neighboring marker, newest deletion.
	page, err := b.page(t, "", 1+2+4+4+1+1)
	if err != nil || len(page.Changes) != 2 {
		t.Fatalf("shared sources: %d changes, err %v", len(page.Changes), err)
	}
	b.seed(t, journalRoot+"deleted_conversations/neighbor", map[string]any{"deleted_at": b.now.Add(-48 * time.Hour)})
	page, err = b.page(t, "", 1+2+4+4+1+1)
	assertJournalPage(t, page, err, nil, "")
}

func TestJournalRecordingUnverifiable(t *testing.T) {
	b := openJournal(t)
	card := b.card(t, "card", "a", "b")
	b.row(t, journalOwner, "old", b.now, seal(t, b.correction(t, "card", "old", "a", 0, "Red kite", "Red balloon")))
	b.row(t, journalOwner, "plain", b.now, nil)
	for _, sources := range []any{[]any{"card"}, "bad", []any{"wrong-owner"}} {
		card["v3_recording_ids"] = sources
		b.seed(t, journalRoot+"conversations/wrong-owner", map[string]any{"recording": true, "owner_uid": "another"})
		b.seed(t, journalRoot+"conversations/card", card)
		if body := b.answer(t); strings.Contains(body, "Red") || !strings.Contains(body, "plain") {
			t.Error("unverified speech shown or independent row lost")
		}
	}
	b.card(t, "other", "a", "b")
	b.row(t, journalOwner, "ok", b.now.Add(-time.Minute), seal(t, b.correction(t, "other", "ok", "b", 1, "Blue sail", "Blue boat")))
	many := make([]any, 251)
	for i := range many {
		many[i] = fmt.Sprint(i)
	}
	card["v3_recording_ids"] = many
	b.seed(t, journalRoot+"conversations/card", card)
	page, err := b.page(t, "", 1+3+4+4+1)
	assertJournalPage(t, page, err, []string{"plain", "ok"}, "")
}

func TestJournalRecordingLegacyAndSpeaker(t *testing.T) {
	b := openJournal(t)
	b.card(t, "card", "", "")
	b.seed(t, journalRoot+"deleted_conversations/card-one", map[string]any{"deleted_at": b.now.Add(-48 * time.Hour)})
	for i := range 2 {
		sid := uuid.NewSHA1(uuid.NameSpaceURL, []byte(fmt.Sprintf("omi/conversations/card/transcript-segments/%d", i))).String()
		id := fmt.Sprintf("speaker-%d", i)
		row := b.correction(t, "card", id, sid, i, "Guest", "Alex")
		change := fixtureValue[map[string]any](t, row["change"])
		change["kind"], change["edit_kind"] = "label_speaker", "speaker"
		overlay := fixtureValue[map[string]any](t, row["transcript_overlay"])
		corrections := fixtureValue[[]any](t, overlay["corrections"])
		entry := fixtureValue[map[string]any](t, corrections[0])
		entry["kind"], entry["legacy_anchor"], entry["conversation_id"] = "speaker", true, "card"
		b.row(t, journalOwner, id, b.now, seal(t, row))
	}
	row := b.correction(t, "card", "array", "", 1, "Red kite", "Red balloon")
	delete(row, "transcript_overlay")
	change := fixtureValue[map[string]any](t, row["change"])
	change["edit_kind"] = "title"
	row["edits"] = []any{map[string]any{"collection": "conversations", "document_id": "card",
		"before": map[string]any{"transcript_segments": map[string]any{"present": true}}}}
	b.row(t, journalOwner, "array", b.now, seal(t, row))
	body := b.answer(t)
	if strings.Contains(body, "Red") || strings.Contains(body, "speaker-0") || !strings.Contains(body, "speaker-1") || strings.Contains(body, "array") {
		t.Error("legacy and unanchored changes were not resolved against captured positions")
	}
}

func TestJournalRecordingUnavailableCard(t *testing.T) {
	b := openJournal(t)
	b.row(t, journalOwner, "old", b.now, seal(t, b.correction(t, "card", "old", "a", 0, "Red kite", "Red balloon")))
	if strings.Contains(b.answer(t), "Red") {
		t.Error("missing card")
	}
	card := b.card(t, "card", "a", "b")
	card["sync_merged_into"] = "destination"
	b.seed(t, journalRoot+"conversations/card", card)
	if strings.Contains(b.answer(t), "Red") {
		t.Error("absorbed card")
	}
	delete(card, "sync_merged_into")
	card["deleted"] = true
	b.seed(t, journalRoot+"conversations/card", card)
	if strings.Contains(b.answer(t), "Red") {
		t.Error("deleted card")
	}
}

func TestJournalRecordingPlanLock(t *testing.T) {
	b := openJournal(t)
	b.card(t, "card", "a", "b")
	b.row(t, journalOwner, "old", b.now, seal(t, b.correction(t, "card", "old", "a", 0, "Red kite", "Red balloon")))
	start := b.now
	end := b.now.Add(10 * time.Second)
	recording := map[string]any{"recording": true, "is_locked": true, "started_at": start, "finished_at": end,
		"claims": []any{map[string]any{"conversation_id": "card", "start": start, "end": end}}}
	b.seed(t, journalRoot+"conversations/card-one", recording)
	locked := b.answer(t)
	delete(recording, "is_locked")
	b.seed(t, journalRoot+"conversations/card-one", recording)
	if !strings.Contains(locked, "Red balloon") || locked != b.answer(t) {
		t.Error("plan lock counted as removal")
	}
}

func TestJournalRecordingShiftedBounds(t *testing.T) {
	b := openJournal(t)
	card := b.card(t, "card", "a", "b")
	card["status"] = "completed"
	b.seed(t, journalRoot+"conversations/card", card)
	b.row(t, journalOwner, "old", b.now, seal(t, b.correction(t, "card", "old", "a", 0, "Red kite", "Red balloon")))
	b.row(t, journalOwner, "kept", b.now, seal(t, b.correction(t, "card", "kept", "b", 1, "Blue sail", "Blue boat")))
	start, end := b.now, b.now.Add(10*time.Second)
	recording := map[string]any{"recording": true, "started_at": start, "finished_at": end,
		"claims": []any{map[string]any{"conversation_id": "card", "start": start, "end": end}}}
	recording["deleted_spans"] = []any{map[string]any{"start": start, "end": end}}
	b.seed(t, journalRoot+"conversations/card-one", recording)
	if body := b.answer(t); strings.Contains(body, "Red") || !strings.Contains(body, "Blue boat") {
		t.Error("deleted span without marker")
	}
	b.row(t, journalOwner, "idless", b.now, seal(t, b.correction(t, "card", "idless", "", 1, "Blue sail", "Blue raft")))
	card["status"] = "in_progress"
	card["started_at"] = end
	card["transcript_segments"] = []any{
		map[string]any{"id": "b", "start": 1, "end": 4, "text": "Blue sail"},
		map[string]any{"id": "c", "start": 5, "end": 9, "text": "Blue scarf"},
	}
	b.seed(t, journalRoot+"conversations/card", card)
	b.seed(t, journalRoot+"deleted_conversations/earlier", map[string]any{"deleted_at": b.now.Add(-24 * time.Hour)})
	if body := b.answer(t); strings.Contains(body, "Red") || strings.Contains(body, "idless") || !strings.Contains(body, "Blue boat") {
		t.Error("changed bounds or equal line count lost selection")
	}
}

func TestJournalRecordingUndone(t *testing.T) {
	b := openJournal(t)
	b.card(t, "card", "a", "b")
	for i, sid := range []string{"a", "b"} {
		row := b.correction(t, "card", sid, sid, i, []string{"Red kite", "Blue sail"}[i], "Edited")
		change := fixtureValue[map[string]any](t, row["change"])
		change["undone"] = true
		overlay := fixtureValue[map[string]any](t, row["transcript_overlay"])
		corrections := fixtureValue[[]any](t, overlay["corrections"])
		entry := fixtureValue[map[string]any](t, corrections[0])
		entry["undone"] = true
		b.row(t, journalOwner, sid, b.now, seal(t, row))
	}
	b.seed(t, journalRoot+"deleted_conversations/card-one", map[string]any{"deleted_at": b.now})
	if body := b.answer(t); strings.Contains(body, "Red") || !strings.Contains(body, "Blue sail") || !strings.Contains(body, `"undone":true`) {
		t.Error("undone corrections did not follow their lines")
	}
}

func TestJournalRecordingUnnamedItems(t *testing.T) {
	b := openJournal(t)
	b.card(t, "card", "a", "b")
	for _, kind := range []string{"memory", "close_task"} {
		for _, state := range []string{"gone", "live", "deleted"} {
			id := kind + "-" + state
			row := b.correction(t, "", "entry-"+id, "", 0, "Text of "+id, "Updated")
			delete(row, "transcript_overlay")
			change := fixtureValue[map[string]any](t, row["change"])
			change["edit_kind"], change["refs"] = kind, []any{}
			collection := "memory_items"
			if kind == "memory" {
				row["before"] = closedMemory(id, "Text of "+id, "card")
				row["memory_edit"] = map[string]any{"memory_id": id, "content": "Updated"}
			} else {
				collection = "action_items"
				row["edits"] = []any{map[string]any{"collection": collection, "document_id": id}}
			}
			b.row(t, journalOwner, id, b.now, seal(t, row))
			if state != "gone" {
				b.seed(t, journalRoot+collection+"/"+id, map[string]any{"status": "active", "conversation_id": "card", "deleted": state == "deleted"})
			}
		}
	}
	b.seed(t, journalRoot+"deleted_conversations/card-one", map[string]any{"deleted_at": b.now})
	body := b.answer(t)
	if strings.Contains(body, "gone") || strings.Contains(body, "deleted") || strings.Contains(body, "Red") || strings.Contains(body, `"diff":`) {
		t.Error("unavailable independent item or speech remained")
	}
	for _, kind := range []string{"memory", "close_task"} {
		if !strings.Contains(body, "Text of "+kind+"-live") {
			t.Errorf("lost %s", kind)
		}
	}
}

func fixtureValue[T any](t *testing.T, raw any) T {
	t.Helper()
	value, ok := raw.(T)
	if !ok {
		t.Fatalf("unexpected fixture type %T", raw)
	}
	return value
}
