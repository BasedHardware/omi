package reviewstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// besideJournal is a journal about one conversation, "kept", which shares the recording "rec" with a deleted one.
type besideJournal struct {
	journalBench
	card, rec, marker map[string]any
	deleted           time.Time
}

func openBesideJournal(t *testing.T) besideJournal {
	t.Helper()
	b := besideJournal{journalBench: openJournal(t)}
	b.deleted = b.now.Add(-5 * 24 * time.Hour)
	b.card = map[string]any{
		"v3_recording_ids": []any{"rec"}, "started_at": b.said(0), "finished_at": b.said(60),
		"v3_clean_of_deletions": []any{"gone"}, "v3_cleaned_at": b.deleted.Add(time.Minute),
	}
	b.marker = map[string]any{"deleted_at": b.deleted}
	b.rec = map[string]any{"recording": true, "deleted_spans": []any{b.span("gone", 190, 220)}, "claims": []any{b.span("kept", 0, 60)}}
	return b
}

// said is a second of the recording, which began eight days ago.
func (b besideJournal) said(second int) time.Time {
	return b.now.Add(-8*24*time.Hour + time.Duration(second)*time.Second)
}

func (b besideJournal) span(id string, start, end int) map[string]any {
	return map[string]any{"conversation_id": id, "start": b.said(start), "end": b.said(end)}
}

// write stores the conversation and its recording. Each kind of change that quotes a conversation is written twice:
// before the deletion and two days after it.
func (b besideJournal) write(t *testing.T) {
	t.Helper()
	owner := "users/" + journalOwner
	b.seed(t, owner+"/deleted_conversations/gone", b.marker)
	if b.card != nil {
		b.seed(t, owner+"/conversations/kept", b.card)
	}
	b.seed(t, owner+"/conversations/rec", b.rec)
	for name, at := range map[string]time.Time{"old": b.deleted.Add(-24 * time.Hour), "new": b.deleted.Add(48 * time.Hour)} {
		word := map[string]string{"old": "Secret", "new": "Plain"}[name]
		change := func(kind string, change, rest map[string]any) {
			fields := map[string]any{"change_id": name + "-" + kind, "kind": "other", "title": "Edit", "undone": false, "created_at": at.Format(time.RFC3339), "refs": []any{}}
			maps.Copy(fields, change)
			row := map[string]any{"change": fields}
			maps.Copy(row, rest)
			b.row(t, journalOwner, name+"-"+kind, at, seal(t, row))
		}
		change("line", map[string]any{"edit_kind": "transcript", "before": word + " line", "after": "x"}, map[string]any{
			"transcript_overlay": map[string]any{"conversation_id": "kept", "corrections": []any{
				map[string]any{"kind": "transcript", "segment_id": "s", "start": 70.0, "before": word + " line", "after": "x", "undone": false},
			}},
		})
		change("title", map[string]any{"edit_kind": "title"}, map[string]any{"edits": []any{map[string]any{
			"collection": "conversations", "document_id": "kept",
			"before": map[string]any{"structured.title": word + " title"}, "after": map[string]any{"structured.title": "x"},
		}}})
		change("label", map[string]any{
			"refs":    []any{map[string]any{"type": "conversation", "id": "kept", "label": word + " label"}},
			"context": map[string]any{"conversation_title": word, "segments": []any{map[string]any{"text": word + " speech"}}, "main_index": 0},
		}, nil)
	}
}

// shown is the changes that the owner sees, and the page as it is sent.
func (b besideJournal) shown(t *testing.T) (ids []string, body string) {
	t.Helper()
	page, err := b.store.Changes(t.Context(), apitest.CallForTest(t, journalOwner), "")
	if err != nil {
		t.Fatal(err)
	}
	ids = []string{}
	for _, change := range page.Changes {
		ids = append(ids, change.ID)
	}
	slices.Sort(ids)
	raw, err := json.Marshal(page)
	if err != nil {
		t.Fatal(err)
	}
	return ids, string(raw)
}

var newChanges, allChanges = []string{"new-label", "new-line", "new-title"},
	[]string{"new-label", "new-line", "new-title", "old-label", "old-line", "old-title"}

// The journal keeps the words of a conversation as they were. Words that were deleted beside it are in the entries from
// before the deletion too, so those are hidden, whenever they were written.
func TestJournalHidesOldChangesOfAConversationBesideADeletion(t *testing.T) {
	none := []string{}
	for name, tc := range map[string]struct {
		change func(b *besideJournal)
		want   []string
	}{
		"cleaned since": {func(*besideJournal) {}, newChanges},
		"the deletion lies elsewhere in the recording": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.rec["deleted_spans"] = []any{b.span("gone", 180, 200)}
		}, newChanges},
		"cleaned of one that the last line can run into": {func(b *besideJournal) { b.rec["deleted_spans"] = []any{b.span("gone", 60, 90)} }, newChanges},
		"the last line can run into it": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.rec["deleted_spans"] = []any{b.span("gone", 179, 200)}
		}, none},
		"it ends where the conversation starts": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.rec["deleted_spans"] = []any{b.span("gone", -30, 0)}
		}, newChanges},
		"the conversation ends before it starts": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.card["started_at"], b.card["finished_at"] = b.said(60), b.said(0)
			b.rec["deleted_spans"] = []any{b.span("gone", 10, 30)}
		}, none},
		"the conversation has no length": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.card["finished_at"] = b.said(0)
			b.rec["deleted_spans"] = []any{b.span("gone", 400, 430)}
		}, none},
		"not cleaned yet": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.rec["deleted_spans"] = []any{b.span("gone", 50, 90)}
		}, none},
		"cleaned after the later changes":  {func(b *besideJournal) { b.card["v3_cleaned_at"] = b.deleted.Add(47 * time.Hour) }, none},
		"nobody knows when it was cleaned": {func(b *besideJournal) { delete(b.card, "v3_cleaned_at") }, none},
		"a line is named": {func(b *besideJournal) {
			b.card["v3_beside_unmarked"] = []any{map[string]any{"conversation_id": "gone", "ids": []any{"s"}}}
		}, none},
		"a time is named": {func(b *besideJournal) { b.card["v3_beside_unmarked"] = []any{b.span("gone", 3, 9)} }, none},
		"a time is named as text": {func(b *besideJournal) {
			b.card["v3_beside_unmarked"] = []any{map[string]any{"conversation_id": "gone", "start": b.said(3).Format(time.RFC3339), "end": b.said(9)}}
		}, newChanges},
		"a time of no deletion is named": {func(b *besideJournal) { b.card["v3_beside_unmarked"] = []any{b.span("", 3, 9), b.span("a/b", 3, 9)} }, newChanges},
		"a line is named and the rest not cleaned": {func(b *besideJournal) {
			b.card = map[string]any{"v3_beside_unmarked": []any{map[string]any{"conversation_id": "gone", "ids": []any{"s"}}}}
		}, none},
		"a time is named and the rest not cleaned": {func(b *besideJournal) {
			b.card = map[string]any{"v3_beside_unmarked": []any{b.span("gone", 3, 9)}}
		}, none},
		"a line of an unknown deletion is named": {func(b *besideJournal) {
			b.card = map[string]any{"v3_beside_unmarked": []any{map[string]any{"ids": []any{"s"}}}}
		}, none},
		"only the conversation says so": {func(b *besideJournal) { delete(b.rec, "deleted_spans") }, newChanges},
		"only its claim is left": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.rec["deleted_spans"] = nil
			b.rec["claims"] = []any{b.span("gone", 190, 220)}
		}, newChanges},
		"it reaches into the conversation, cleaned since": {func(b *besideJournal) { b.rec["deleted_spans"] = []any{b.span("gone", 50, 90)} }, newChanges},
		"its claim reaches into the conversation": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.rec["deleted_spans"] = nil
			b.rec["claims"] = []any{b.span("gone", 50, 90)}
		}, none},
		"the recording was merged into another": {func(b *besideJournal) {
			b.card["v3_recording_ids"] = []any{"first"}
			b.card["v3_clean_of_deletions"] = nil
			b.rec["sync_merged_from"] = []any{"first"}
		}, newChanges},
		"the recording says it was merged, and the other one does not": {func(b *besideJournal) {
			b.card["v3_recording_ids"] = []any{"first"}
			b.card["v3_clean_of_deletions"] = nil
		}, none},
		"a merged recording still holds a deleted part": {func(b *besideJournal) {
			b.card["v3_recording_ids"] = []any{"holds"}
			b.card["v3_clean_of_deletions"] = nil
			b.rec["sync_merged_from"] = []any{"holds"}
		}, none},
		"a merged recording is still there": {func(b *besideJournal) {
			b.card["v3_recording_ids"] = []any{"lives"}
			b.card["v3_clean_of_deletions"] = nil
			b.rec["sync_merged_from"] = []any{"lives"}
		}, none},
		"a merged recording gave its claims to a third one": {func(b *besideJournal) {
			b.card["v3_recording_ids"] = []any{"moved"}
			b.card["v3_clean_of_deletions"] = nil
			b.rec["sync_merged_from"] = []any{"moved"}
		}, none},
		"nobody knows which one was deleted": {func(b *besideJournal) {
			b.rec["deleted_spans"] = []any{map[string]any{"start": b.said(60), "end": b.said(90)}}
		}, none},
		"nobody knows which one was deleted elsewhere": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.rec["deleted_spans"] = []any{b.span("", 190, 220), b.span("unknown", 190, 220)}
		}, allChanges},
		"when a deletion elsewhere was is not on its marker, which was written just now": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.rec["deleted_spans"] = []any{b.span("gone", 190, 220)}
			b.marker["deleted_at"] = "x"
		}, none},
		"cleaned, and when it was deleted is not known": {func(b *besideJournal) {
			b.card["v3_clean_of_deletions"] = []any{"unknown"}
			b.rec["deleted_spans"] = []any{b.span("unknown", 50, 90)}
		}, newChanges},
		"the claim of one that was merged into another": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.marker["sync_merged_into"] = "kept"
			b.rec = map[string]any{"claims": []any{b.span("gone", 50, 90)}}
		}, allChanges},
		"the claim of one that a merge kept": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.marker["kept_by_merge"] = true
			b.rec = map[string]any{"claims": []any{b.span("gone", 50, 90)}}
		}, allChanges},
		"it is stored no longer, and nobody deleted it": {func(b *besideJournal) { b.card = nil }, newChanges},
		"the deleted part cannot be read":               {func(b *besideJournal) { b.rec["deleted_spans"] = "x" }, none},
		"when it was deleted is not known":              {func(b *besideJournal) { b.rec["deleted_spans"] = []any{b.span("unknown", 60, 90)} }, none},
		"the end of the deleted part is not known": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.rec["deleted_spans"] = []any{map[string]any{"conversation_id": "gone", "start": b.said(60)}}
		}, none},
		"the deleted part ends before it starts": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.rec["deleted_spans"] = []any{b.span("gone", 70, 20)}
		}, none},
		"the deleted part has no length": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.rec["deleted_spans"] = []any{b.span("gone", 70, 70)}
		}, none},
		"a claim is one word far away": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			b.rec["deleted_spans"] = nil
			b.rec["claims"] = []any{b.span("gone", 190, 190)}
		}, newChanges},
		"the name on a claim is none": {func(b *besideJournal) { b.rec["claims"] = []any{b.span("kept", 0, 60), b.span("a/b", 61, 90)} }, none},
		"a clean proof without a readable name proves nothing": {func(b *besideJournal) {
			b.card["v3_clean_of_deletions"] = []any{"a/b", ""}
			delete(b.card, "v3_cleaned_at")
			delete(b.rec, "deleted_spans")
		}, allChanges},
		"nor does it for a part with that name": {func(b *besideJournal) {
			b.card["v3_clean_of_deletions"] = []any{"a/b"}
			b.rec["deleted_spans"] = []any{b.span("a/b", 50, 90)}
		}, none},
		"nothing was deleted beside it": {func(b *besideJournal) {
			delete(b.card, "v3_clean_of_deletions")
			delete(b.rec, "deleted_spans")
			b.rec["claims"] = []any{b.span("other", 50, 90)}
		}, allChanges},
		"a mark that cannot be read hides nothing": {func(b *besideJournal) {
			b.card["v3_clean_of_deletions"] = "x"
			b.card["v3_beside_unmarked"] = []any{7, map[string]any{"conversation_id": "gone"},
				map[string]any{"conversation_id": "gone", "ids": "s", "start": b.said(9), "end": b.said(3)}, map[string]any{"ids": []any{"a/b", 7}}}
			delete(b.rec, "deleted_spans")
		}, allChanges},
		"it is no conversation over a recording": {func(b *besideJournal) { b.card = map[string]any{"title": "x"} }, allChanges},
		"its recordings are merged into each other": {func(b *besideJournal) {
			b.card["v3_clean_of_deletions"] = nil
			b.rec = map[string]any{"sync_merged_into": "rec"}
		}, none},
		"its recording is stored no longer": {func(b *besideJournal) {
			b.card["v3_clean_of_deletions"] = nil
			b.card["v3_recording_ids"] = []any{"lost"}
		}, newChanges},
		"the one its recording was merged into is stored no longer": {func(b *besideJournal) {
			b.card["v3_clean_of_deletions"] = nil
			b.rec = map[string]any{"deleted": true, "sync_merged_into": "lost"}
		}, none},
		"a merged recording that holds a deleted part went into one stored no longer": {func(b *besideJournal) {
			b.card["v3_clean_of_deletions"] = nil
			b.rec = map[string]any{"deleted": true, "sync_merged_into": "lost", "deleted_spans": []any{b.span("gone", 0, 9)}}
		}, none},
		"which recordings it has cannot be read":    {func(b *besideJournal) { b.card["v3_recording_ids"] = "rec" }, none},
		"a recording of it has no name":             {func(b *besideJournal) { b.card["v3_recording_ids"] = []any{7} }, newChanges},
		"its recording was deleted":                 {func(b *besideJournal) { b.rec["deleted"] = true }, none},
		"the sound of its recording was erased":     {func(b *besideJournal) { b.rec["v3_audio_erased"] = true }, none},
		"the sound of its recording is to go":       {func(b *besideJournal) { b.rec["v3_audio_purge_pending"] = true }, none},
		"its recording handed its conversations on": {func(b *besideJournal) { b.rec["v3_claims_transferred_to"] = "other" }, none},
		"the claims cannot be read":                 {func(b *besideJournal) { b.rec["claims"] = "x" }, none},
		"nobody knows whose claim it is": {func(b *besideJournal) {
			b.rec["claims"] = []any{b.span("kept", 0, 60), map[string]any{"start": b.said(60), "end": b.said(90)}}
		}, none},
		"its times are text": {func(b *besideJournal) {
			b.card["v3_cleaned_at"] = b.deleted.Add(time.Minute).Format(time.RFC3339)
			b.card["started_at"], b.card["finished_at"] = b.said(0).Format(time.RFC3339), b.said(60).Format(time.RFC3339)
			b.marker["deleted_at"] = b.deleted.Format(time.RFC3339)
			b.rec["deleted_spans"] = []any{map[string]any{
				"conversation_id": "gone", "start": b.said(60).Format(time.RFC3339), "end": b.said(90).Format(time.RFC3339),
			}}
		}, none}, // The backend stores timestamps. What another reader could take for another time is no time here.
	} {
		t.Run(name, func(t *testing.T) {
			b := openBesideJournal(t)
			for id, other := range map[string]map[string]any{
				"first": {}, "lives": {"deleted": false}, "holds": {"deleted_spans": []any{b.span("gone", 0, 9)}}, "moved": {"v3_claims_transferred_to": "third"},
			} {
				merged := map[string]any{"recording": true, "deleted": true, "sync_merged_into": "rec"}
				maps.Copy(merged, other)
				b.seed(t, "users/"+journalOwner+"/conversations/"+id, merged)
			}
			tc.change(&b)
			b.write(t)
			got, body := b.shown(t)
			if !slices.Equal(got, tc.want) {
				t.Errorf("shown = %v, want %v", got, tc.want)
			}
			if strings.Contains(body, "Secret") != (len(tc.want) == len(allChanges)) {
				t.Errorf("the words from before the deletion: %s", body)
			}
		})
	}
}

// Until a deletion has been compared with the conversation, nothing says that this one holds none of its words.
func TestJournalWaitsForTheComparison(t *testing.T) {
	none := []string{}
	for name, tc := range map[string]struct {
		unchecked any
		want      []string
	}{
		"with all beside it":     {map[string]any{"recordings": []any{"rec"}}, none},
		"with this one":          {map[string]any{"left": []any{"other", "kept"}}, none},
		"it will never be":       {map[string]any{"left": []any{}, "blind": []any{"kept"}}, none},
		"with another":           {map[string]any{"left": []any{"other"}, "blind": []any{"third"}}, newChanges},
		"with something else":    {map[string]any{"left": []any{7}}, none},
		"with none":              {map[string]any{"left": []any{}}, newChanges},
		"that cannot be read":    {"x", none},
		"with nobody knows whom": {map[string]any{"left": "x"}, none},
		"what it cannot be compared with cannot be read": {map[string]any{"left": []any{}, "blind": "x"}, none},
		"with nothing at all":                            {map[string]any{}, newChanges},
	} {
		for _, clean := range []bool{false, true} {
			t.Run(name, func(t *testing.T) {
				b := openBesideJournal(t)
				b.marker["v3_beside_unchecked"] = tc.unchecked
				want := newChanges
				if !clean {
					delete(b.card, "v3_clean_of_deletions")
					want = tc.want
				}
				b.write(t)
				if got, _ := b.shown(t); !slices.Equal(got, want) {
					t.Errorf("clean %v: shown = %v, want %v", clean, got, want)
				}
			})
		}
	}
}

// Another device can have heard the same words. Then only the marker of the deletion names its conversation.
func TestJournalWaitsForTheComparisonWithAnotherDevice(t *testing.T) {
	none := []string{}
	merge := func(field string) map[string]any {
		return map[string]any{"merge_metadata": map[string]any{field: []any{"first-half"}}}
	}
	for name, tc := range map[string]struct {
		card, check, marker map[string]any
		want                []string
	}{
		"it is named":                          {check: map[string]any{"left": []any{"kept"}}, want: none},
		"it will never be compared":            {check: map[string]any{"left": []any{}, "blind": []any{"kept"}}, want: none},
		"another is named":                     {check: map[string]any{"left": []any{"other"}}, want: allChanges},
		"one that was synced into it":          {card: map[string]any{"sync_merged_from": []any{"first-half"}}, check: map[string]any{"left": []any{"first-half"}}, want: none},
		"one that was merged into it":          {card: map[string]any{"external_data": merge("source_conversation_ids")}, check: map[string]any{"left": []any{"first-half"}}, want: none},
		"one from a merge before":              {card: map[string]any{"external_data": merge("earlier_source_ids")}, check: map[string]any{"left": []any{"first-half"}}, want: none},
		"one that joined it":                   {card: map[string]any{"external_data": merge("joined_source_ids")}, check: map[string]any{"left": []any{"first-half"}}, want: none},
		"none is named yet":                    {check: map[string]any{"start": -30, "end": 5}, want: none},
		"its last line ends in it":             {check: map[string]any{"start": -300, "end": -100}, want: none},
		"its last line ended before":           {check: map[string]any{"start": -300, "end": -100, "last_said": -90}, want: allChanges},
		"when its last line was is unreadable": {check: map[string]any{"start": -300, "end": -121, "last_said": "x"}, want: none},
		"named, without a recording":           {card: map[string]any{"v3_recording_ids": nil}, check: map[string]any{"left": []any{"kept"}}, want: none},
		"beside one without a recording":       {card: map[string]any{"v3_recording_ids": nil}, check: map[string]any{"start": 5, "end": 30}, want: none},
		"long before one without":              {card: map[string]any{"v3_recording_ids": nil}, check: map[string]any{"start": -300, "end": -121}, want: allChanges},
		"it lies long before":                  {check: map[string]any{"start": -300, "end": -121}, want: allChanges},
		"it began in the last line":            {check: map[string]any{"start": 179, "end": 300}, want: none},
		"it began after":                       {check: map[string]any{"start": 181, "end": 300}, want: allChanges},
		"when it was said is not known":        {check: map[string]any{"end": 5}, want: none},
		"the conversation ended before":        {card: map[string]any{"finished_at": -1}, check: map[string]any{"start": 400, "end": 420}, want: none},
		"it ended before it began":             {check: map[string]any{"start": 400, "end": 300}, want: none},
		"it lies far away on its recording":    {check: map[string]any{"recordings": []any{"other", "rec"}, "start": 400, "end": 420}, want: none},
		"it lies on one merged into it":        {check: map[string]any{"recordings": []any{"absorbed"}, "start": 400, "end": 420}, want: none},
		"it lies on one its own went into":     {card: map[string]any{"v3_recording_ids": []any{"absorbed"}}, check: map[string]any{"recordings": []any{"rec"}, "start": 400, "end": 420}, want: none},
		"a merge took it, nobody deleted it":   {check: map[string]any{"left": []any{"kept"}}, marker: map[string]any{"sync_merged_into": "kept"}, want: allChanges},
	} {
		t.Run(name, func(t *testing.T) {
			b := openBesideJournal(t)
			b.card["v3_clean_of_deletions"] = nil
			maps.Copy(b.card, tc.card)
			if second, ok := b.card["finished_at"].(int); ok {
				b.card["finished_at"] = b.said(second)
			}
			delete(b.rec, "deleted_spans")
			b.rec["sync_merged_from"] = []any{"absorbed"}
			b.seed(t, "users/"+journalOwner+"/conversations/absorbed", map[string]any{"recording": true, "deleted": true, "sync_merged_into": "rec"})
			check := map[string]any{"recordings": []any{"another"}, "until": b.deleted}
			for field, value := range tc.check {
				if second, ok := value.(int); ok {
					value = b.said(second)
				}
				check[field] = value
			}
			marker := map[string]any{"deleted_at": b.deleted, "v3_beside_unchecked": check}
			maps.Copy(marker, tc.marker)
			b.seed(t, "users/"+journalOwner+"/deleted_conversations/elsewhere", marker)
			b.write(t)
			if got, _ := b.shown(t); !slices.Equal(got, tc.want) {
				t.Errorf("shown = %v, want %v", got, tc.want)
			}
		})
	}
}

// A change shows the words of a task, and of a memory it rewrote or merged, as they were. Those words came from a
// conversation that the change does not name.
func TestJournalHidesOldTasksAndMemoriesOfAConversationBesideADeletion(t *testing.T) {
	b := openBesideJournal(t)
	owner := "users/" + journalOwner
	b.seed(t, owner+"/conversations/apart", map[string]any{"title": "x"})
	b.seed(t, owner+"/action_items/missing", map[string]any{"conversation_id": "missing"})
	b.seed(t, owner+"/action_items/kept", map[string]any{"conversation_id": "kept"})
	b.seed(t, owner+"/action_items/apart", map[string]any{"conversation_id": "apart"})
	b.write(t)
	for name, at := range map[string]time.Time{"old": b.deleted.Add(-24 * time.Hour), "new": b.deleted.Add(48 * time.Hour)} {
		change := func(kind string, rest map[string]any) {
			row := map[string]any{"change": map[string]any{
				"change_id": name + "-" + kind, "kind": "other", "title": "Edit", "undone": false, "created_at": at.Format(time.RFC3339), "refs": []any{},
			}}
			maps.Copy(row, rest)
			b.row(t, journalOwner, name+"-"+kind, at, seal(t, row))
		}
		for _, id := range []string{"kept", "apart"} {
			change("task-"+id, map[string]any{"edits": []any{map[string]any{"collection": "action_items", "document_id": id}}})
			change("rewrite-"+id, map[string]any{"before": closedMemory("one", "Words", id)})
		}
		change("merge", map[string]any{"before": []any{closedMemory("one", "Words", "apart"), closedMemory("two", "Words", "kept")}})
		// The conversation behind them is stored no longer, as after a merge by hand: nothing says what was deleted beside it.
		change("task-missing", map[string]any{"edits": []any{map[string]any{"collection": "action_items", "document_id": "missing"}}})
		change("rewrite-missing", map[string]any{"before": closedMemory("one", "Words", "missing")})
		change("both-missing", map[string]any{"before": closedMemory("one", "Words", "missing", "apart")})
		// Its words can be from either one, so one that was beside a deletion is enough.
		change("both", map[string]any{"before": closedMemory("one", "Words", "kept", "apart")})
	}
	want := []string{
		"new-both", "new-both-missing", "new-label", "new-line", "new-merge", "new-rewrite-apart", "new-rewrite-kept", "new-rewrite-missing",
		"new-task-apart", "new-task-kept", "new-task-missing", "new-title", "old-both-missing", "old-rewrite-apart", "old-task-apart",
	}
	if got, _ := b.shown(t); !slices.Equal(got, want) {
		t.Errorf("shown = %v, want %v", got, want)
	}
}

// An edit stores what stood there before it, which a pass over the conversation may not have cleaned yet.
func TestJournalHidesTheFirstDayAfterADeletionBeside(t *testing.T) {
	for _, tc := range []struct {
		after time.Duration
		want  []string
	}{{24 * time.Hour, []string{}}, {24*time.Hour + time.Second, newChanges}} {
		t.Run(tc.after.String(), func(t *testing.T) {
			b := openBesideJournal(t)
			b.marker["deleted_at"] = b.deleted.Add(48*time.Hour - tc.after)
			b.write(t)
			if got, _ := b.shown(t); !slices.Equal(got, tc.want) {
				t.Errorf("shown = %v, want %v", got, tc.want)
			}
		})
	}
}

// Whether something was deleted beside a conversation has to be known: the page fails, and a retry can help.
func TestJournalFailsWhenTheRecordingCannotBeRead(t *testing.T) {
	b := openBesideJournal(t)
	b.write(t)
	for _, after := range []int{2, 3} { // The conversation is read first, then its recording and the marker.
		ctx, cancel := context.WithCancel(t.Context())
		seen := 0
		b.after["users/conversations"] = func() {
			if seen++; seen == after {
				cancel()
			}
		}
		page, err := b.store.Changes(ctx, apitest.CallForTest(t, journalOwner), "")
		delete(b.after, "users/conversations")
		refusal, refused := errors.AsType[*apix.Error](err)
		if ctx.Err() == nil {
			cancel()
			continue // Fewer reads than that.
		}
		if !refused || refusal.Status != 503 || page.Changes != nil {
			t.Errorf("after %d: page = %+v, err = %v; want a retryable 503", after, page, err)
		}
	}
}
