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
)

// maskedRows reads some fields of these documents, in the order of ids.
type maskedRows interface {
	GetMasked(collection string, ids, fields []string) ([]docstore.Snapshot, error)
}

// besideFields is what tells whether words beside a conversation were deleted: its recordings, and the marks a deletion
// leaves on it (backend/database/conversation_disclosure.py MARKS_BESIDE).
func besideFields() []string {
	return []string{"v3_recording_ids", "v3_clean_of_deletions", "v3_beside_unmarked", "started_at", "finished_at"}
}

// deletion is one deletion beside a conversation. open: the conversation can still hold its words. claimed: only a
// recording's claim names it, so it counts once its marker exists.
type deletion struct {
	id            string
	open, claimed bool
}

// quoted tells how long the changes of a conversation can hold words that were deleted beside it: every one, or those
// made until a time.
type quoted struct {
	every bool
	until time.Time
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
// words as they were, so the ones from before the deletion are hidden, and those of the day after it: an edit stores what
// stood there before it, which may not have been cleaned yet.
func deletedBeside(tx maskedRows, changes []map[string]any, living map[string]map[string]any) (map[string]quoted, error) {
	cards := map[string]map[string]any{}
	for _, row := range changes {
		for _, id := range changeConversations(row) {
			if card := living[id]; card != nil {
				cards[id] = card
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
	out := map[string]quoted{}
	for id, deletions := range found {
		out[id] = quotedUntil(deletions, markers)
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
	rows, err := tx.GetMasked("deleted_conversations", ids, []string{"deleted_at"})
	if err != nil {
		return nil, errors.Join(docstore.ErrDeletionsUnread, err)
	}
	markers := make(map[string]docstore.Snapshot, len(ids))
	for i, id := range ids {
		markers[id] = rows[i]
	}
	return markers, nil
}

func quotedUntil(deletions []deletion, markers map[string]docstore.Snapshot) quoted {
	var q quoted
	for _, one := range deletions {
		marker := markers[one.id]
		if one.claimed && !marker.Exists {
			continue // It lives.
		}
		at, dated := marker.Fields["deleted_at"].(time.Time)
		q.every = q.every || one.open || !dated
		if end := at.Add(cleanupLead); dated && end.After(q.until) {
			q.until = end
		}
	}
	return q
}

// beside lists the deletions beside one conversation: those it names itself, and those in its recordings.
func beside(id string, card map[string]any, recordings map[string]map[string]any) []deletion {
	clean := map[string]bool{}
	var out []deletion
	for _, value := range list(card["v3_clean_of_deletions"]) {
		if name := text(value); name != "" {
			clean[name] = true
			out = append(out, deletion{id: name})
		}
	}
	for _, value := range list(card["v3_beside_unmarked"]) {
		if name := text(asObject(value)["conversation_id"]); name != "" { // A mark nobody can read hides nothing.
			out = append(out, deletion{id: name, open: !clean[name]})
		}
	}
	for _, value := range list(card["v3_recording_ids"]) {
		row := recordings[text(value)]
		for hops := 0; hops < maxMergeHops && text(row["sync_merged_into"]) != ""; hops++ {
			row = recordings[text(row["sync_merged_into"])]
		}
		for _, one := range deletedFrom(row, id, card) {
			one.open = one.open && !clean[one.id]
			out = append(out, one)
		}
	}
	return out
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
		out = append(out, deletion{id: text(span["conversation_id"]), open: meets(card, span)})
	}
	for _, item := range list(recording["claims"]) {
		claim := asObject(item)
		if name := text(claim["conversation_id"]); name != "" && name != id {
			out = append(out, deletion{id: name, open: meets(card, claim), claimed: true})
		}
	}
	return out
}

// meets reports whether a stretch of a recording reaches into the time of the conversation, or that this cannot be told.
func meets(card, stretch map[string]any) bool {
	start, okStart := card["started_at"].(time.Time)
	end, okEnd := card["finished_at"].(time.Time)
	from, okFrom := stretch["start"].(time.Time)
	to, okTo := stretch["end"].(time.Time)
	known := okStart && okEnd && okFrom && okTo
	return !known || from.Before(end) && to.After(start)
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
		rows, err := tx.GetMasked(conversationRows, ids, []string{"deleted_spans", "claims", "sync_merged_into"})
		if err != nil {
			return nil, errors.Join(docstore.ErrDeletionsUnread, err)
		}
		for i, row := range rows {
			found[ids[i]] = row.Fields
			want(row.Fields["sync_merged_into"])
		}
	}
	return found, nil
}
