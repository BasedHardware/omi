package usercontentstore

import (
	"errors"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// The oracle for this file is backend/database/public_sources.py. Both read the cases in
// contracts/public_answer_sources.json.

// mostSteps is _MOST_STEPS: what lies further away can't be shown.
const mostSteps = 32

// errHidden means one of the rows can't be shown, whatever the others say.
var errHidden = errors.New("usercontentstore: source hidden")

// errUnclear means that a deletion marker doesn't say what became of the words. That is no answer, not a no.
var errUnclear = errors.New("usercontentstore: unclear deletion marker")

// mergedBySync and mergedByHand are _MERGED_BY_SYNC and _MERGED_BY_HAND: what was merged into a
// conversation.
const mergedBySync = "sync_merged_from"

func mergedByHand() []string {
	const merge = "external_data.merge_metadata."
	return []string{merge + "source_conversation_ids", merge + "earlier_source_ids"}
}

const recordingsField = "v3_recording_ids"

func sourceFields() []string {
	fields := []string{
		"id", "owner_uid", "deleted", "sync_merged_into", "v3_audio_erased", "v3_audio_purge_pending",
		recordingsField, mergedBySync, "pairing_pending",
	}
	return slices.Concat(fields, mergedByHand(), playback.PairingRuleFields())
}

// behind holds the rows and deletion markers of some conversations, and of all that was merged
// into or from them.
type behind struct {
	tx         docstore.TenantReadTx
	owner      string
	rows       map[string]docstore.Snapshot
	markers    map[string]docstore.Snapshot
	links      map[string][]string
	donors     map[string][]string
	byHand     map[string][]string
	recordings []string
	user       record
}

// anyHidden reports whether one of these conversations, or anything it was made from, is gone or
// untrusted.
func anyHidden(tx docstore.TenantReadTx, owner string, ids []string) (bool, error) {
	b := &behind{
		tx: tx, owner: owner,
		rows: map[string]docstore.Snapshot{}, markers: map[string]docstore.Snapshot{},
		links: map[string][]string{}, donors: map[string][]string{}, byHand: map[string][]string{},
	}
	shown, err := b.shown(ids)
	if errors.Is(err, errHidden) {
		return true, nil
	}
	return !shown, err
}

func (b *behind) shown(ids []string) (bool, error) {
	if err := b.read(ids); err != nil {
		return false, err
	}
	// Each one counts its own steps: a row that another one led to may still be too far from this one.
	if slices.ContainsFunc(ids, b.tooFar) {
		return false, nil
	}
	// A conversation lists only stored recordings, so a missing one was removed.
	for _, id := range slices.Concat(ids, b.recordings) {
		if live, err := b.endsLive(id); err != nil || !live {
			return false, err
		}
	}
	for holder, donors := range b.donors {
		for _, donor := range donors {
			if merged, err := b.mergedIn(donor, holder); err != nil || !merged {
				return false, err
			}
		}
	}
	return true, nil
}

// read looks at the named conversations and at all they lead to.
func (b *behind) read(named []string) error {
	isRead := func(id string) bool { _, read := b.links[id]; return read }
	ids := named
	for range mostSteps {
		if len(ids) == 0 {
			break
		}
		var next []string
		for chunk := range slices.Chunk(ids, 100) {
			linked, err := b.readChunk(chunk)
			if err != nil {
				return err
			}
			next = append(next, linked...)
		}
		slices.Sort(next)
		ids = slices.DeleteFunc(slices.Compact(next), isRead)
	}
	if len(ids) > 0 {
		return errHidden
	}
	return nil
}

// tooFar reports whether something id leads to is more steps away than are followed.
func (b *behind) tooFar(id string) bool {
	seen, ahead := map[string]bool{id: true}, []string{id}
	for range mostSteps {
		var next []string
		for _, near := range ahead {
			for _, link := range b.links[near] {
				if !seen[link] {
					seen[link] = true
					next = append(next, link)
				}
			}
		}
		ahead = next
	}
	return len(ahead) > 0
}

func (b *behind) readChunk(ids []string) (next []string, err error) {
	markers, err := b.tx.GetMany("deleted_conversations", ids)
	if err != nil {
		return nil, err
	}
	rows, err := b.tx.GetMasked("conversations", ids, sourceFields())
	if err != nil {
		return nil, err
	}
	for i, id := range ids {
		b.markers[id], b.rows[id] = markers[i], rows[i]
		linked, err := b.linked(id)
		if err != nil {
			return nil, err
		}
		b.links[id] = linked
		next = append(next, linked...)
	}
	return next, nil
}

// linked lists the other conversations to look at because of this one, or errHidden if its row
// can't be shown.
func (b *behind) linked(id string) ([]string, error) {
	into, err := b.mergedInto(id)
	if err != nil {
		return nil, err
	}
	var next []string
	if into != "" {
		next = append(next, into)
	}
	if !b.rows[id].Exists {
		return next, nil
	}
	row := b.rows[id].Fields
	if row["id"] != nil && row["id"] != id || row["owner_uid"] != nil && row["owner_uid"] != b.owner {
		return nil, errHidden
	}
	if playback.PairingPending(row) {
		return nil, errHidden
	}
	allowed, err := playback.PairingAllows(row, b.account)
	if err != nil {
		return nil, err
	}
	if !allowed || playback.Truthy(row["v3_audio_erased"]) || playback.Truthy(row["v3_audio_purge_pending"]) {
		return nil, errHidden
	}
	itself := func(donor string) bool { return donor == id }
	for _, field := range mergedByHand() {
		donors, listErr := listedIDs(row, field)
		if listErr != nil {
			return nil, listErr
		}
		b.byHand[id] = append(b.byHand[id], slices.DeleteFunc(donors, itself)...)
	}
	donors, err := listedIDs(row, mergedBySync)
	if err != nil {
		return nil, err
	}
	b.donors[id] = slices.Concat(b.byHand[id], slices.DeleteFunc(donors, itself))
	recordings, err := listedIDs(row, recordingsField)
	if err != nil {
		return nil, err
	}
	b.recordings = append(b.recordings, recordings...)
	return slices.Concat(next, b.donors[id], recordings), nil
}

// account is the owner's own document, read at most once.
func (b *behind) account() (record, error) {
	if b.user == nil {
		user := record{}
		if _, err := b.tx.Get(nil, &user); err != nil {
			return nil, err
		}
		b.user = user
	}
	return b.user, nil
}

// ownerDeletedFields are set only by the owner's delete of a conversation. It can come after a merge
// that left a marker.
func ownerDeletedFields() []string {
	return []string{"owner_deleted", "deleted", "erases_voice_samples", "erasure_armed", "legal_hold_deferred"}
}

// ownerDeleted reports whether a deletion marker is the owner's, so that no merge kept the words. The
// caller reads kept_by_merge and ownerDeletedFields. As as_deleted (backend/database/conversation_markers.py).
func ownerDeleted(marker record) bool {
	set := func(field string) bool { return playback.Truthy(marker[field]) }
	return marker["kept_by_merge"] == false || slices.ContainsFunc(ownerDeletedFields(), set)
}

// unclearMerge reports whether a marker that is not the owner's doesn't say for sure if a merge kept the
// words, or where. As merge_is_unclear (backend/database/conversation_markers.py).
func unclearMerge(marker record, id string) bool {
	into, isText := marker["sync_merged_into"].(string)
	_, isBool := marker["kept_by_merge"].(bool)
	return marker["conversation_id"] != nil && marker["conversation_id"] != id ||
		marker["kept_by_merge"] != nil && !isBool ||
		marker["sync_merged_into"] != nil && (!isText || !docstore.StorableID(into))
}

// mergedInto is where a merge took the words of a conversation, empty for nowhere. A marker decides
// over the row. The one of an owner's deletion names nothing. It is errUnclear if the marker is broken, or
// if the row names another place.
func (b *behind) mergedInto(id string) (string, error) {
	fields := b.rows[id].Fields
	if b.markers[id].Exists {
		fields = b.markers[id].Fields
		if ownerDeleted(fields) {
			return "", nil
		}
		redirect := b.rows[id].Fields["sync_merged_into"]
		if unclearMerge(fields, id) || fields["sync_merged_into"] != nil && playback.Truthy(redirect) && redirect != fields["sync_merged_into"] {
			return "", errUnclear
		}
	}
	if !playback.Truthy(fields["sync_merged_into"]) {
		return "", nil
	}
	into := playback.Text(fields["sync_merged_into"])
	if !docstore.StorableID(into) {
		return "", errHidden
	}
	return into, nil
}

func (b *behind) marked(id string) bool { return b.markers[id].Exists }

// way lists the conversation and those its words went to, up to holder if they get there. It is
// errHidden where that has no end, and errUnclear if a deletion marker is part of the circle.
func (b *behind) way(id, holder string) ([]string, error) {
	var way []string
	for id != "" {
		if slices.Contains(way, id) && slices.ContainsFunc(way, b.marked) {
			return nil, errUnclear
		}
		if len(way) == mostSteps || slices.Contains(way, id) {
			return nil, errHidden
		}
		if way = append(way, id); id == holder {
			break
		}
		into, err := b.mergedInto(id)
		if err != nil {
			return nil, err
		}
		id = into
	}
	return way, nil
}

// endsLive reports whether the words are in a live conversation, here or where merges took them.
func (b *behind) endsLive(id string) (bool, error) {
	way, err := b.way(id, "")
	if err != nil || slices.ContainsFunc(way, b.marked) {
		return false, err
	}
	end := b.rows[way[len(way)-1]]
	return end.Exists && !playback.Truthy(end.Fields["deleted"]), nil
}

// mergedIn reports whether merges, and not the owner, removed what holder was made from.
func (b *behind) mergedIn(donor, holder string) (bool, error) {
	way, err := b.way(donor, holder)
	if err != nil {
		return false, err
	}
	end := way[len(way)-1]
	if end == holder {
		return true, nil
	}
	if b.markers[end].Exists {
		return false, nil
	}
	if !b.rows[end].Exists {
		// A merge by hand removes its sources and leaves no marker. A merge by sync keeps them.
		return slices.Contains(b.byHand[holder], end), nil
	}
	return slices.Contains(b.donors[holder], end) && !playback.Truthy(b.rows[end].Fields["deleted"]), nil
}

// listedIDs reads a list of conversation ids at a dotted path. A list that names something nobody
// can look up hides its row.
func listedIDs(row record, path string) ([]string, error) {
	var value any = row
	for name := range strings.SplitSeq(path, ".") {
		value = playback.Map(value)[name]
	}
	if value == nil {
		return nil, nil
	}
	items, ok := value.([]any)
	if !ok {
		return nil, errHidden
	}
	ids := make([]string, 0, len(items))
	for _, item := range items {
		id, ok := item.(string)
		if !ok || !docstore.StorableID(id) {
			return nil, errHidden
		}
		ids = append(ids, id)
	}
	return ids, nil
}
