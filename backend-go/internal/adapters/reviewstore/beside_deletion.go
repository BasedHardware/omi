package reviewstore

import (
	"errors"
	"maps"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	conversationRows = "conversations"
	maxMergeHops     = 16
	// maxBeside is the largest number of documents one page looks up here: more is no answer (DeletedConversations).
	maxBeside = 5000
	// cleanedAt is when a conversation last became clean of a deletion beside it (CLEANED_AT). uncheckedBeside, on the
	// marker of a deletion, is what still has to be compared with it.
	cleanedAt, uncheckedBeside = "v3_cleaned_at", "v3_beside_unchecked"
)

// maskedRows reads some fields of these documents, in the order of ids.
type maskedRows interface {
	GetMasked(collection string, ids, fields []string) ([]docstore.Snapshot, error)
}

// besideFields is what tells whether words beside a conversation were deleted: its recordings, and the marks a deletion
// leaves on it (backend/database/conversation_disclosure.py MARKS_BESIDE).
func besideFields() []string {
	return []string{"v3_recording_ids", "v3_clean_of_deletions", cleanedAt, "v3_beside_unmarked", "started_at", "finished_at"}
}

// deletion is one deletion beside a conversation. open: the conversation can still hold its words. near: it touches the
// conversation, if only at its edge. clean: the conversation is proven to hold none of its words. claimed: only a
// recording's claim names it, so it counts once its owner's marker exists.
type deletion struct {
	id                         string
	open, near, clean, claimed bool
}

// quoted tells how long the changes of a conversation can hold words that were deleted beside it: every one, or those
// made until a time. lost: it is neither stored nor deleted, as after a merge by hand, so nothing says what was beside it.
type quoted struct {
	every, lost bool
	until       time.Time
}

// hides reports whether a change made at created can show such words.
func (q quoted) hides(created any) bool {
	at, dated := created.(time.Time)
	return q.every || !q.until.IsZero() && (!dated || !at.After(q.until))
}

// quotesDeleted reports whether a change can show words that were deleted beside a conversation it quotes.
func quotesDeleted(row map[string]any, older map[string]quoted) bool {
	return slices.ContainsFunc(changeConversations(row), func(id string) bool { return older[id].hides(row["created_at"]) })
}

// deletedBeside answers for the living conversations that changes quote. A recording holds several conversations, and one
// that was deleted can have shared a line, a title or an overview with the one a change quotes. The change keeps the
// words as they were, so the ones from before the deletion are hidden, and those from before the conversation was cleaned
// of it: an edit stores what stood there before it.
func deletedBeside(tx maskedRows, changes []map[string]any, living map[string]map[string]any) (map[string]quoted, error) {
	cards := map[string]map[string]any{}
	out := map[string]quoted{}
	for _, row := range changes {
		for _, id := range changeConversations(row) {
			if card, asked := living[id]; card != nil {
				cards[id] = card
			} else if asked {
				out[id] = quoted{lost: true}
			}
		}
	}
	recordings, err := recordingsOf(tx, cards)
	if err != nil {
		return nil, err
	}
	found := map[string][]deletion{}
	for id, card := range cards {
		found[id] = beside(id, card, recordings)
	}
	markers, err := markersOf(tx, found)
	if err != nil {
		return nil, err
	}
	for id, deletions := range found {
		out[id] = quotedUntil(id, cards[id], deletions, markers)
	}
	return out, nil
}

func markersOf(tx maskedRows, found map[string][]deletion) (map[string]docstore.Snapshot, error) {
	asked := map[string]bool{}
	for _, deletions := range found {
		for _, one := range deletions {
			if docstore.StorableID(one.id) {
				asked[one.id] = true
			}
		}
	}
	ids := slices.Sorted(maps.Keys(asked))
	rows, err := readBeside(tx, "deleted_conversations", ids, "deleted_at", uncheckedBeside, "sync_merged_into", "kept_by_merge")
	if err != nil {
		return nil, err
	}
	markers := make(map[string]docstore.Snapshot, len(ids))
	for i, id := range ids {
		markers[id] = rows[i]
	}
	return markers, nil
}

// readBeside is GetMasked with a limit. Without every row nobody knows what was deleted.
func readBeside(tx maskedRows, collection string, ids []string, fields ...string) ([]docstore.Snapshot, error) {
	if len(ids) > maxBeside {
		return nil, docstore.ErrDeletionsUnread
	}
	rows, err := tx.GetMasked(collection, ids, fields)
	if err != nil {
		return nil, errors.Join(docstore.ErrDeletionsUnread, err)
	}
	return rows, nil
}

func quotedUntil(id string, card map[string]any, deletions []deletion, markers map[string]docstore.Snapshot) quoted {
	var q quoted
	for _, one := range deletions {
		marker := markers[one.id]
		if one.claimed && (!marker.Exists || merged(marker.Fields)) {
			continue // It lives, there or in the conversation it was merged into.
		}
		at, dated := marker.Fields["deleted_at"].(time.Time)
		if one.clean {
			cleaned, known := card[cleanedAt].(time.Time)
			if q.every = q.every || !known; cleaned.After(at) {
				at = cleaned
			}
			dated = true
		}
		// One that lies elsewhere in the recording says nothing about the conversation, as on its page.
		q.every = q.every || !one.clean && (one.open || !dated && one.near || waits(marker.Fields[uncheckedBeside], id))
		if end := at.Add(cleanupLead); dated && end.After(q.until) {
			q.until = end
		}
	}
	return q
}

// merged reports a marker that a merge left, not the owner.
func merged(marker map[string]any) bool {
	return text(marker["sync_merged_into"]) != "" || truthy(marker["kept_by_merge"])
}

// waits reports whether a deletion still has to be compared with the conversation: with all beside it, or with those left.
func waits(unchecked any, id string) bool {
	check := asObject(unchecked)
	if len(check) == 0 {
		return false
	}
	return check["left"] == nil || slices.Contains(slices.Concat(list(check["left"]), list(check["blind"])), any(id))
}

// beside lists the deletions beside one conversation: those it names itself, and those in its recordings.
func beside(id string, card map[string]any, recordings map[string]map[string]any) []deletion {
	clean := map[string]bool{}
	var out []deletion
	for _, value := range list(card["v3_clean_of_deletions"]) {
		if name := text(value); name != "" {
			clean[name] = true
			out = append(out, deletion{id: name, clean: true})
		}
	}
	for _, value := range list(card["v3_beside_unmarked"]) {
		if mark := asObject(value); namesLines(mark) {
			name := text(mark["conversation_id"]) // Without one it is a deletion that nobody can look up.
			out = append(out, deletion{id: name, open: true, clean: clean[name]})
		}
	}
	for _, value := range list(card["v3_recording_ids"]) {
		row := recordings[text(value)]
		for hops := 0; hops < maxMergeHops && text(row["sync_merged_into"]) != ""; hops++ {
			row = recordings[text(row["sync_merged_into"])]
		}
		for _, one := range deletedFrom(row, id, card) {
			one.clean = clean[one.id]
			out = append(out, one)
		}
	}
	return out
}

// namesLines reports whether a mark says which lines it means, by id or by a time. One that says neither hides nothing:
// the living words of the conversation must not go with it (conversation_disclosure.unmarked_lines).
func namesLines(mark map[string]any) bool {
	start, okStart := mark["start"].(time.Time)
	end, okEnd := mark["end"].(time.Time)
	return okStart && okEnd && start.Before(end) ||
		slices.ContainsFunc(list(mark["ids"]), func(id any) bool { return docstore.StorableID(text(id)) })
}

// deletedFrom lists what was deleted from one recording, and the other conversations that still claim a part of it.
func deletedFrom(recording map[string]any, id string, card map[string]any) []deletion {
	var out []deletion
	spans, readable := recording["deleted_spans"].([]any)
	if recording["deleted_spans"] != nil && !readable {
		out = append(out, deletion{open: true})
	}
	for _, item := range spans {
		span := asObject(item)
		open, near := meets(card, span)
		out = append(out, deletion{id: text(span["conversation_id"]), open: open, near: near})
	}
	for _, item := range list(recording["claims"]) {
		claim := asObject(item)
		if name := text(claim["conversation_id"]); name != "" && name != id {
			open, near := meets(card, claim)
			out = append(out, deletion{id: name, open: open, near: near, claimed: true})
		}
	}
	return out
}

// meets reports whether a stretch of a recording reaches into the time of the conversation, and whether it at least
// touches it. Both are true when this cannot be told.
func meets(card, stretch map[string]any) (into, touches bool) {
	start, okStart := card["started_at"].(time.Time)
	end, okEnd := card["finished_at"].(time.Time)
	from, okFrom := stretch["start"].(time.Time)
	to, okTo := stretch["end"].(time.Time)
	known := okStart && okEnd && okFrom && okTo
	return !known || from.Before(end) && to.After(start), !known || !from.After(end) && !to.Before(start)
}

// recordingsOf reads the recordings of these conversations, and the ones they were merged into.
func recordingsOf(tx maskedRows, cards map[string]map[string]any) (map[string]map[string]any, error) {
	found := map[string]map[string]any{}
	var next []string
	want := func(value any) {
		id := text(value)
		if _, read := found[id]; !read && docstore.StorableID(id) {
			found[id] = nil
			next = append(next, id)
		}
	}
	for _, card := range cards {
		for _, id := range list(card["v3_recording_ids"]) {
			want(id)
		}
	}
	for hops := 0; len(next) > 0 && hops <= maxMergeHops; hops++ {
		ids := next
		next = nil
		rows, err := readBeside(tx, conversationRows, ids, "deleted_spans", "claims", "sync_merged_into")
		if err != nil {
			return nil, err
		}
		for i, row := range rows {
			found[ids[i]] = row.Fields
			want(row.Fields["sync_merged_into"])
		}
	}
	return found, nil
}
