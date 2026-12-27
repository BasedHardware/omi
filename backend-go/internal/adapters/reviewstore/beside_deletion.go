package reviewstore

import (
	"errors"
	"maps"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

const (
	conversationRows, deletionMarkers = "conversations", "deleted_conversations"
	maxMergeHops                      = 16
	// maxBeside is the largest number of documents of one kind that a page looks up here: more is no answer
	// (DeletedConversations).
	maxBeside  = 5000
	markerPage = 500
	// cleanedAt is when a conversation last became clean of a deletion beside it (CLEANED_AT). uncheckedBeside, on the
	// marker of a deletion, is what still has to be compared with it.
	cleanedAt, uncheckedBeside = "v3_cleaned_at", "v3_beside_unchecked"
	// lastLine is how far the last line of a conversation is expected to run past its end.
	lastLine = 2 * time.Minute
)

// besideReads reads some fields of documents, by id in the order of ids or as a page of a collection.
type besideReads interface {
	GetMasked(collection string, ids, fields []string) ([]docstore.Snapshot, error)
	ScanChildren(parent []string, scan docstore.GroupScan) ([]docstore.ScanRow, error)
}

// besideFields is what tells whether words beside a conversation were deleted: its recordings, the conversations it was
// merged from, and the marks a deletion leaves on it (backend/database/conversation_disclosure.py MARKS_BESIDE).
func besideFields() []string {
	return []string{"v3_recording_ids", "v3_clean_of_deletions", cleanedAt, "v3_beside_unmarked", "started_at", "finished_at",
		"sync_merged_from", "external_data.merge_metadata"}
}

func markerFields() []string {
	return []string{"deleted_at", uncheckedBeside, "sync_merged_into", "kept_by_merge"}
}

// deletion is one deletion beside a conversation. open: the conversation can still hold its words. near: it touches the
// conversation, if only at its edge. clean: the conversation is proven to hold none of its words. claimed: only a
// recording names it, so it counts once its owner's marker exists.
type deletion struct {
	id                         string
	open, near, clean, claimed bool
}

// quoted tells how long the changes of a conversation can hold words that were deleted beside it: every one, or those
// made until a time. When a recording of it is stored no longer (lost), nothing says what was beside it. missing: it is
// itself neither stored nor deleted, as after a merge by hand.
type quoted struct {
	every, lost, missing bool
	until                time.Time
}

// hides reports whether a change made at created can show such words.
func (q quoted) hides(created any) bool {
	at, dated := created.(time.Time)
	return q.every || !q.until.IsZero() && (!dated || !at.After(q.until))
}

// goneFor adds to the deleted conversations those whose words, in a change of this time, can be the words of one that was
// deleted beside them. That is not known of a lost one, so it counts when a conversation was deleted since the change was
// made, and a missing one does when the change itself names it. origins are those its memories and tasks came from.
func goneFor(row map[string]any, origins []string, deleted docstore.DeletedSet, older map[string]quoted, newest func() ([]docstore.ScanRow, error)) (docstore.DeletedSet, error) {
	gone, named := maps.Clone(deleted), changeConversations(row)
	for i, id := range slices.Concat(named, origins) {
		q := older[id]
		hidden := q.hides(row["created_at"])
		if !hidden && (q.lost || q.missing && i < len(named)) {
			var err error
			if hidden, err = deletedSince(row, newest); err != nil {
				return nil, err
			}
		}
		if hidden {
			gone[id] = true
		}
	}
	return gone, nil
}

// deletedBeside answers for the conversations that changes quote and nobody deleted. A recording holds several
// conversations, and one that was deleted can have shared a line, a title or an overview with the one a change quotes. The
// change keeps the words as they were, so the ones from before the deletion are hidden, and those from before the
// conversation was cleaned of it: an edit stores what stood there before it.
func deletedBeside(tx besideReads, living map[string]docstore.Snapshot) (map[string]quoted, error) {
	cards, out := map[string]map[string]any{}, map[string]quoted{}
	for id, row := range living {
		if out[id] = (quoted{missing: !row.Exists}); row.Fields["v3_recording_ids"] != nil ||
			row.Fields["v3_beside_unmarked"] != nil || row.Fields["v3_clean_of_deletions"] != nil {
			cards[id] = row.Fields
		}
	}
	if len(cards) == 0 {
		return out, nil // None of them lies on a recording.
	}
	recordings, err := recordingsOf(tx, cards)
	if err != nil {
		return nil, err
	}
	unchecked, err := uncheckedMarkers(tx)
	if err != nil {
		return nil, err
	}
	found, lost := map[string][]deletion{}, map[string]bool{}
	for id, card := range cards {
		found[id], lost[id] = beside(id, card, recordings, unchecked)
	}
	markers, err := markersOf(tx, found, unchecked)
	if err != nil {
		return nil, err
	}
	for id, deletions := range found {
		q := quotedUntil(id, cards[id], deletions, markers)
		q.lost = lost[id]
		out[id] = q
	}
	return out, nil
}

// uncheckedMarkers reads the deletions that still have to be compared with a conversation. Another device can have heard
// the same words, and only the marker names its conversation.
func uncheckedMarkers(tx besideReads) (map[string]map[string]any, error) {
	scan := docstore.GroupScan{Collection: deletionMarkers, Fields: markerFields(), Limit: markerPage,
		Orders: []docstore.ScanOrder{{Field: uncheckedBeside + ".until"}}}
	found := map[string]map[string]any{}
	for {
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, errors.Join(docstore.ErrDeletionsUnread, err)
		}
		for _, row := range rows {
			found[row.Path[strings.LastIndex(row.Path, "/")+1:]] = row.Fields
		}
		if len(rows) < markerPage {
			return found, nil
		}
		if len(found) >= maxBeside {
			return nil, docstore.ErrDeletionsUnread
		}
		if scan, err = scan.AfterRow(rows[len(rows)-1]); err != nil {
			return nil, errors.Join(docstore.ErrDeletionsUnread, err)
		}
	}
}

// markersOf adds to the markers that are read already those of the other deletions, a missing one without fields.
func markersOf(tx besideReads, found map[string][]deletion, read map[string]map[string]any) (map[string]map[string]any, error) {
	asked := map[string]bool{}
	for _, deletions := range found {
		for _, one := range deletions {
			if _, known := read[one.id]; !known && docstore.StorableID(one.id) {
				asked[one.id] = true
			}
		}
	}
	ids := slices.Sorted(maps.Keys(asked))
	if len(ids) > maxBeside {
		return nil, docstore.ErrDeletionsUnread
	}
	rows, err := readBeside(tx, deletionMarkers, ids, markerFields()...)
	if err != nil {
		return nil, err
	}
	markers := maps.Clone(read)
	for i, id := range ids {
		if rows[i].Exists {
			markers[id] = rows[i].Fields
		}
	}
	return markers, nil
}

// readBeside is GetMasked, and says that a retry can help. Without every row nobody knows what was deleted.
func readBeside(tx besideReads, collection string, ids []string, fields ...string) ([]docstore.Snapshot, error) {
	rows, err := tx.GetMasked(collection, ids, fields)
	if err != nil {
		return nil, errors.Join(docstore.ErrDeletionsUnread, err)
	}
	return rows, nil
}

func quotedUntil(id string, card map[string]any, deletions []deletion, markers map[string]map[string]any) quoted {
	var q quoted
	for _, one := range deletions {
		marker, exists := markers[one.id]
		if one.claimed && (!exists || merged(marker)) {
			continue // It lives, there or in the conversation it was merged into.
		}
		at, dated := pyvalue.Instant(marker["deleted_at"])
		if one.clean {
			cleaned, known := pyvalue.Instant(card[cleanedAt])
			if q.every = q.every || !known; cleaned.After(at) {
				at = cleaned
			}
			dated = true
		}
		// One that lies elsewhere in the recording says nothing about the conversation, as on its page.
		q.every = q.every || !one.clean && (one.open || !dated && one.near || waits(marker[uncheckedBeside], id, card, true))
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

// waits reports whether a deletion still has to be compared with the conversation: it names the conversation, or one that
// was merged into it, or it names none yet. Then that is all on its recordings (shared) and all at its time.
func waits(unchecked any, id string, card map[string]any, shared bool) bool {
	check := asObject(unchecked)
	left, named := check["left"].([]any)
	blind, readable := check["blind"].([]any)
	if !named || !readable && check["blind"] != nil {
		return truthy(unchecked) && (shared || besideInTime(card, check))
	}
	merge := asObject(asObject(card["external_data"])["merge_metadata"])
	names := slices.Concat([]any{id}, list(card["sync_merged_from"]), list(merge["source_conversation_ids"]),
		list(merge["earlier_source_ids"]), list(merge["joined_source_ids"]))
	return slices.ContainsFunc(slices.Concat(left, blind), func(owed any) bool {
		return text(owed) != "" && slices.ContainsFunc(names, func(name any) bool { return text(name) == text(owed) })
	})
}

// besideInTime reports whether the conversation has lines at the time of a deletion, or that this cannot be told. The last
// line of either one can run past its end.
func besideInTime(card, check map[string]any) bool {
	start, okStart := pyvalue.Instant(card["started_at"])
	end, okEnd := pyvalue.Instant(card["finished_at"])
	from, okFrom := pyvalue.Instant(check["start"])
	to, okTo := pyvalue.Instant(check["last_said"])
	if !okTo {
		to, okTo = pyvalue.Instant(check["end"])
		to = to.Add(lastLine)
	}
	return !okStart || !okEnd || !okFrom || !okTo || from.Before(end.Add(lastLine)) && to.After(start)
}

// beside lists the deletions beside one conversation: those it names itself, those in its recordings, and those that are
// still to be compared with it. lost: one of its recordings is stored no longer.
func beside(id string, card map[string]any, recordings map[string]docstore.Snapshot, unchecked map[string]map[string]any) (out []deletion, lost bool) {
	clean := map[string]bool{}
	for _, value := range list(card["v3_clean_of_deletions"]) {
		if name := text(value); name != "" {
			clean[name] = true
			out = append(out, deletion{id: name, clean: true})
		}
	}
	for _, value := range list(card["v3_beside_unmarked"]) {
		// Such a line can still be stored, so a change of any time can quote it.
		if mark := asObject(value); namesLines(mark) {
			out = append(out, deletion{open: true})
		}
	}
	ids, readable := card["v3_recording_ids"].([]any)
	if card["v3_recording_ids"] != nil && !readable {
		out = append(out, deletion{open: true})
	}
	for _, value := range ids {
		row := survivor(recordings, text(value))
		if !row.Exists {
			lost = true
			continue
		}
		if withdrawn(row.Fields) {
			out = append(out, deletion{open: true})
		}
		out = append(out, deletedFrom(row.Fields, id, card)...)
	}
	for name, marker := range unchecked {
		if !merged(marker) && waits(marker[uncheckedBeside], id, card, false) {
			out = append(out, deletion{id: name, open: true})
		}
	}
	for i, one := range out {
		out[i].clean = one.id != "" && clean[one.id]
	}
	return out, lost
}

// survivor is the recording that a recording was merged into, or itself.
func survivor(recordings map[string]docstore.Snapshot, name string) docstore.Snapshot {
	row := recordings[name]
	for hops := 0; hops < maxMergeHops && text(row.Fields["sync_merged_into"]) != ""; hops++ {
		row = recordings[text(row.Fields["sync_merged_into"])]
	}
	return row
}

// withdrawn reports a recording that was itself deleted, or of which nobody can tell what was: a chain of merges that does
// not end, and claims that moved to another one.
func withdrawn(recording map[string]any) bool {
	return text(recording["sync_merged_into"]) != "" || slices.ContainsFunc(goneRecording(), func(field string) bool { return truthy(recording[field]) })
}

func goneRecording() []string {
	return []string{"deleted", "v3_audio_erased", "v3_audio_purge_pending", "v3_claims_transferred_to"}
}

// namesLines reports whether a mark says which lines it means, by id or by a time. One that says neither hides nothing:
// the living words of the conversation must not go with it (conversation_disclosure.unmarked_lines).
func namesLines(mark map[string]any) bool {
	start, okStart := pyvalue.Instant(mark["start"])
	end, okEnd := pyvalue.Instant(mark["end"])
	return okStart && okEnd && start.Before(end) || slices.ContainsFunc(list(mark["ids"]), func(value any) bool {
		id := text(value)
		return id != "" && !strings.Contains(id, "/")
	})
}

// deletedFrom lists what was deleted from one recording, and the other conversations that still claim a part of it. What
// cannot be read counts as a deletion of the conversation's own time.
func deletedFrom(recording map[string]any, id string, card map[string]any) []deletion {
	var out []deletion
	for _, field := range []string{"deleted_spans", "claims"} {
		if _, readable := recording[field].([]any); recording[field] != nil && !readable {
			out = append(out, deletion{open: true})
		}
	}
	for _, item := range list(recording["deleted_spans"]) {
		span := asObject(item)
		open, near := meets(card, span)
		out = append(out, deletion{id: text(span["conversation_id"]), open: open, near: near})
	}
	for _, item := range list(recording["claims"]) {
		claim := asObject(item)
		open, near := meets(card, claim)
		if name := text(claim["conversation_id"]); name == "" {
			out = append(out, deletion{open: true})
		} else if name != id {
			out = append(out, deletion{id: name, open: open, near: near, claimed: true})
		}
	}
	return out
}

// meets reports whether a stretch of a recording reaches into the time of the conversation, and whether it at least
// touches it. Both are true when this cannot be told.
func meets(card, stretch map[string]any) (into, touches bool) {
	start, okStart := pyvalue.Instant(card["started_at"])
	end, okEnd := pyvalue.Instant(card["finished_at"])
	from, okFrom := pyvalue.Instant(stretch["start"])
	to, okTo := pyvalue.Instant(stretch["end"])
	known := okStart && okEnd && okFrom && okTo
	return !known || from.Before(end) && to.After(start), !known || !from.After(end) && !to.Before(start)
}

// recordingsOf reads the recordings of these conversations, and the ones they were merged into.
func recordingsOf(tx besideReads, cards map[string]map[string]any) (map[string]docstore.Snapshot, error) {
	found := map[string]docstore.Snapshot{}
	var next []string
	want := func(value any) {
		id := text(value)
		if _, read := found[id]; !read && docstore.StorableID(id) {
			found[id] = docstore.Snapshot{}
			next = append(next, id)
		}
	}
	for _, card := range cards {
		for _, id := range list(card["v3_recording_ids"]) {
			want(id)
		}
	}
	for hops := 0; len(next) > 0 && hops <= maxMergeHops; hops++ {
		if len(found) > maxBeside {
			return nil, docstore.ErrDeletionsUnread
		}
		ids := next
		next = nil
		rows, err := readBeside(tx, conversationRows, ids, append(goneRecording(), "deleted_spans", "claims", "sync_merged_into")...)
		if err != nil {
			return nil, err
		}
		for i, row := range rows {
			found[ids[i]] = row
			want(row.Fields["sync_merged_into"])
		}
	}
	return found, nil
}
