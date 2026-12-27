package reviewstore

import (
	"errors"
	"maps"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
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
	return []string{"v3_recording_ids", "v3_clean_of_deletions", cleanedAt, playback.Unmarked, "started_at", "finished_at",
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
// deleted beside them (retelling). That is not known of a lost or a missing one, so it counts when a conversation was
// deleted since the change was made. origins are those its memories and tasks came from.
func goneFor(row map[string]any, origins []string, deleted docstore.DeletedSet, older map[string]quoted, latest func() ([]docstore.ScanRow, error)) (gone, retelling docstore.DeletedSet, err error) {
	gone, retelling = maps.Clone(deleted), docstore.DeletedSet{}
	for _, id := range slices.Concat(changeConversations(row), origins) {
		q := older[id]
		hidden := q.hides(row["created_at"])
		if hidden {
			retelling[id] = true
		} else if q.lost || q.missing {
			if hidden, err = deletedSince(row, latest); err != nil {
				return nil, nil, err
			}
		}
		if hidden {
			gone[id] = true
		}
	}
	return gone, retelling, nil
}

// latestDeletion returns the marker of the last conversation that the owner deleted, or no row. The marker of a merge is
// passed over. After too many of those it returns a row without a time, which counts as a deletion of any time.
func latestDeletion(tx besideReads) ([]docstore.ScanRow, error) {
	scan := docstore.GroupScan{Collection: deletionMarkers, Fields: markerFields(), Limit: 1, // It is hardly ever a merge.
		Orders: []docstore.ScanOrder{{Field: "deleted_at", Descending: true}}, DocumentIDDescending: true}
	for read := 0; read < maxBeside; {
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, errors.Join(docstore.ErrDeletionsUnread, err)
		}
		if i := slices.IndexFunc(rows, func(row docstore.ScanRow) bool { return !merged(row.Fields) }); i >= 0 {
			return rows[i : i+1], nil
		}
		if len(rows) < scan.Limit {
			return nil, nil
		}
		if scan, err = scan.AfterRow(rows[len(rows)-1]); err != nil {
			return nil, errors.Join(docstore.ErrDeletionsUnread, err)
		}
		read += len(rows)
		scan.Limit = min(markerPage, maxBeside-read)
	}
	return []docstore.ScanRow{{}}, nil
}

// deletedBeside answers for the conversations that changes quote and nobody deleted. A recording holds several
// conversations, and one that was deleted can have shared a line, a title or an overview with the one a change quotes. The
// change keeps the words as they were, so the ones from before the deletion are hidden, and those from before the
// conversation was cleaned of it: an edit stores what stood there before it.
func deletedBeside(tx besideReads, living map[string]docstore.Snapshot) (map[string]quoted, error) {
	cards, out := map[string]map[string]any{}, map[string]quoted{}
	for id, row := range living {
		if out[id] = (quoted{missing: !row.Exists}); row.Exists {
			cards[id] = row.Fields // Also one without a recording: a second device can have heard what was deleted.
		}
	}
	if len(out) == 0 {
		return out, nil
	}
	unchecked, err := uncheckedMarkers(tx)
	if err != nil {
		return nil, err
	}
	for id, q := range out {
		// Nothing says when a missing one was, so each open comparison counts that names it, or names none yet.
		q.every = q.missing && slices.ContainsFunc(slices.Collect(maps.Values(unchecked)), func(marker map[string]any) bool {
			return !merged(marker) && waits(marker[uncheckedBeside], id, nil, true)
		})
		out[id] = q
	}
	recordings, err := recordingsOf(tx, cards)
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
// the same words, and only the marker names its conversation. The query finds a field by its deadline, which the writer
// always stores with it.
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
			found[row.Path[strings.LastIndex(row.Path, "/")+1:]] = datedMarker(row.Fields, row.UpdateTime)
		}
		if len(found) > maxBeside {
			return nil, docstore.ErrDeletionsUnread
		}
		if len(rows) < scan.Limit {
			return found, nil
		}
		scan.Limit = min(markerPage, maxBeside+1-len(found))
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
			markers[id] = datedMarker(rows[i].Fields, rows[i].UpdateTime)
		}
	}
	return markers, nil
}

// datedMarker is a marker with the time of its deletion. One that has none was deleted by the time it was last written.
func datedMarker(marker map[string]any, written time.Time) map[string]any {
	if _, dated := marker["deleted_at"].(time.Time); dated || written.IsZero() {
		return marker
	}
	marker = maps.Clone(marker)
	if marker == nil {
		marker = map[string]any{}
	}
	marker["deleted_at"] = written
	return marker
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
		at, dated := marker["deleted_at"].(time.Time)
		if one.clean {
			cleaned, known := card[cleanedAt].(time.Time)
			if q.every = q.every || !known; cleaned.After(at) {
				at = cleaned
			}
			dated = true
		}
		// One that lies elsewhere in the recording says nothing about the conversation, as on its page.
		q.every = q.every || !one.clean && (one.open || one.near && !dated || waits(marker[uncheckedBeside], id, card, true))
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
// was merged into it, or something that is no name, or it names none yet. Then that is all on its recordings (shared) and
// all at its time.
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
		return text(owed) == "" || slices.ContainsFunc(names, func(name any) bool { return text(name) == text(owed) })
	})
}

// besideInTime reports whether the conversation has lines at the time of a deletion, or that this cannot be told, as of one
// that ends before it starts. The last line of either one can run past its end.
func besideInTime(card, check map[string]any) bool {
	start, okStart := card["started_at"].(time.Time)
	end, okEnd := card["finished_at"].(time.Time)
	from, okFrom := check["start"].(time.Time)
	to, okTo := check["last_said"].(time.Time)
	if check["last_said"] == nil {
		if to, okTo = check["end"].(time.Time); !to.Before(from) {
			to = to.Add(lastLine)
		}
	}
	return !okStart || !okEnd || !okFrom || !okTo || end.Before(start) || to.Before(from) || from.Before(end.Add(lastLine)) && to.After(start)
}

// beside lists the deletions beside one conversation: those it names itself, those in its recordings, and those that are
// still to be compared with it. lost: one of its recordings is stored no longer.
func beside(id string, card map[string]any, recordings map[string]docstore.Snapshot, unchecked map[string]map[string]any) (out []deletion, lost bool) {
	clean := map[string]bool{}
	for _, value := range list(card["v3_clean_of_deletions"]) {
		if name := text(value); docstore.StorableID(name) {
			clean[name] = true
			out = append(out, deletion{id: name, clean: true})
		}
	}
	if playback.NamesDeletedLines(card) {
		// Such a line can still be stored, and an edit keeps what stood there, so a change of any time can quote it. Whether
		// it is stored is not looked up: as long as the conversation names one, none of its changes is shown.
		out = append(out, deletion{open: true})
	}
	ids, readable := card["v3_recording_ids"].([]any)
	if card["v3_recording_ids"] != nil && !readable {
		out = append(out, deletion{open: true})
	}
	for _, value := range ids {
		row, sound := survivor(recordings, text(value))
		if !sound || withdrawn(row.Fields) {
			out = append(out, deletion{open: true})
		}
		lost = lost || !row.Exists
		out = append(out, deletedFrom(row.Fields, id, card)...)
	}
	own := lineage(recordings, ids)
	for name, marker := range unchecked {
		shared := slices.ContainsFunc(list(asObject(marker[uncheckedBeside])["recordings"]), func(value any) bool { return own[text(value)] })
		if !merged(marker) && waits(marker[uncheckedBeside], id, card, shared) {
			out = append(out, deletion{id: name, open: true})
		}
	}
	for i, one := range out {
		out[i].clean = one.id != "" && clean[one.id]
	}
	return out, lost
}

// lineage names these recordings, those they were merged into, and those that were merged into any of them.
func lineage(recordings map[string]docstore.Snapshot, ids []any) map[string]bool {
	found := map[string]bool{}
	for _, value := range ids {
		name := text(value)
		for hops := 0; hops <= maxMergeHops && name != ""; hops++ {
			fields := recordings[name].Fields
			found[name] = true
			for _, from := range list(fields["sync_merged_from"]) {
				if text(from) != "" {
					found[text(from)] = true
				}
			}
			name = text(fields["sync_merged_into"])
		}
	}
	return found
}

// survivor is the recording that a recording was merged into, or itself. sound is false when nobody can tell what was
// deleted from it, as on the page of the conversation (disclosure.resolve): a merge that only one of the two names, also
// because the other one is stored no longer, or a merged one that still holds deleted time.
func survivor(recordings map[string]docstore.Snapshot, name string) (row docstore.Snapshot, sound bool) {
	row, sound = recordings[name], true
	var absorbed []string
	for hops := 0; hops < maxMergeHops && truthy(row.Fields["sync_merged_into"]); hops++ {
		next := text(row.Fields["sync_merged_into"])
		moved := row.Fields["v3_claims_transferred_to"]
		sound = sound && truthy(row.Fields["deleted"]) && !truthy(row.Fields["deleted_spans"]) && (moved == nil || text(moved) == next)
		absorbed, name = append(absorbed, name), next
		row = recordings[name]
	}
	from := list(row.Fields["sync_merged_from"])
	for _, one := range absorbed {
		sound = sound && slices.ContainsFunc(from, func(value any) bool { return text(value) == one })
	}
	return row, sound
}

// withdrawn reports a recording that was itself deleted, or of which nobody can tell what was: a chain of merges that does
// not end, and claims that moved to another one.
func withdrawn(recording map[string]any) bool {
	return truthy(recording["sync_merged_into"]) || slices.ContainsFunc(goneRecording(), func(field string) bool { return truthy(recording[field]) })
}

func goneRecording() []string {
	return []string{"deleted", "v3_audio_erased", "v3_audio_purge_pending", "v3_claims_transferred_to"}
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
		open, near := meets(card, span, false)
		out = append(out, deletion{id: text(span["conversation_id"]), open: open, near: near})
	}
	for _, item := range list(recording["claims"]) {
		claim := asObject(item)
		open, near := meets(card, claim, true)
		if name := text(claim["conversation_id"]); !docstore.StorableID(name) {
			out = append(out, deletion{open: true})
		} else if name != id {
			out = append(out, deletion{id: name, open: open, near: near, claimed: true})
		}
	}
	return out
}

// meets reports whether a stretch of a recording reaches into the time of the conversation, or into that of a line which
// runs past its end, and whether it at least touches it. Both are true when this cannot be told, as when either one ends
// before it starts. This store reads no line, so each stretch that begins soon after the end counts as reaching into it. A
// claim can be a point.
func meets(card, stretch map[string]any, point bool) (into, touches bool) {
	start, okStart := card["started_at"].(time.Time)
	end, okEnd := card["finished_at"].(time.Time)
	from, okFrom := stretch["start"].(time.Time)
	to, okTo := stretch["end"].(time.Time)
	known := okStart && okEnd && okFrom && okTo && start.Before(end) && (from.Before(to) || point && from.Equal(to))
	last := end.Add(lastLine)
	return !known || from.Before(last) && to.After(start), !known || !from.After(last) && !to.Before(start)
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
		rows, err := readBeside(tx, conversationRows, ids, append(goneRecording(), "deleted_spans", "claims", "sync_merged_into", "sync_merged_from")...)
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
