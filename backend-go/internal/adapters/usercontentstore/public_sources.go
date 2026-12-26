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

// mergedInFields is _MERGED_IN: what was merged into a conversation, by sync and by hand.
func mergedInFields() []string {
	const byHand = "external_data.merge_metadata."
	return []string{"sync_merged_from", byHand + "source_conversation_ids", byHand + "earlier_source_ids"}
}

const recordingsField = "v3_recording_ids"

func sourceFields() []string {
	fields := []string{
		"id", "owner_uid", "deleted", "sync_merged_into", "v3_audio_erased", "v3_audio_purge_pending", recordingsField,
	}
	return slices.Concat(fields, mergedInFields(), playback.PairingRuleFields())
}

// behind holds the rows and deletion markers of some conversations, and of all that was merged
// into or from them.
type behind struct {
	tx         docstore.TenantReadTx
	owner      string
	rows       map[string]docstore.Snapshot
	marked     map[string]docstore.Snapshot
	donors     map[string][]string
	recordings []string
	user       record
}

// anyHidden reports whether one of these conversations, or anything it was made from, is gone or
// untrusted.
func anyHidden(tx docstore.TenantReadTx, owner string, ids []string) (bool, error) {
	b := &behind{
		tx: tx, owner: owner,
		rows: map[string]docstore.Snapshot{}, marked: map[string]docstore.Snapshot{}, donors: map[string][]string{},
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
	for _, id := range ids {
		if live, err := b.endsLive(id, false); err != nil || !live {
			return false, err
		}
	}
	for _, id := range b.recordings {
		if live, err := b.endsLive(id, true); err != nil || !live {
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

func (b *behind) read(ids []string) error {
	for range mostSteps {
		slices.Sort(ids)
		ids = slices.DeleteFunc(slices.Compact(ids), func(id string) bool { _, read := b.rows[id]; return read })
		if len(ids) == 0 {
			return nil
		}
		var next []string
		for chunk := range slices.Chunk(ids, 100) {
			linked, err := b.readChunk(chunk)
			if err != nil {
				return err
			}
			next = append(next, linked...)
		}
		ids = next
	}
	return errHidden
}

func (b *behind) readChunk(ids []string) (next []string, err error) {
	markers, err := b.tx.GetMany("deleted_conversations", ids)
	if err != nil {
		return nil, err
	}
	for i, id := range ids {
		if markers[i].Exists {
			b.marked[id] = markers[i]
		}
	}
	rows, err := b.tx.GetMasked("conversations", ids, sourceFields())
	if err != nil {
		return nil, err
	}
	for i, id := range ids {
		b.rows[id] = rows[i]
		if !rows[i].Exists {
			continue
		}
		linked, err := b.linked(id, rows[i].Fields)
		if err != nil {
			return nil, err
		}
		next = append(next, linked...)
	}
	return next, nil
}

// linked lists the other conversations to look at because of this row, or errHidden if the row
// itself can't be shown.
func (b *behind) linked(id string, row record) ([]string, error) {
	if row["id"] != nil && row["id"] != id || row["owner_uid"] != nil && row["owner_uid"] != b.owner {
		return nil, errHidden
	}
	allowed, err := playback.PairingAllows(row, b.account)
	if err != nil {
		return nil, err
	}
	if !allowed || playback.Truthy(row["v3_audio_erased"]) || playback.Truthy(row["v3_audio_purge_pending"]) {
		return nil, errHidden
	}
	for _, field := range mergedInFields() {
		donors, listErr := listedIDs(row, field)
		if listErr != nil {
			return nil, listErr
		}
		b.donors[id] = append(b.donors[id], donors...)
	}
	b.donors[id] = slices.DeleteFunc(b.donors[id], func(donor string) bool { return donor == id })
	recordings, err := listedIDs(row, recordingsField)
	if err != nil {
		return nil, err
	}
	b.recordings = append(b.recordings, recordings...)
	into, err := mergedInto(row)
	if err != nil {
		return nil, err
	}
	next := slices.Concat(b.donors[id], recordings)
	if into != "" {
		next = append(next, into)
	}
	return next, nil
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

// endsLive reports whether the words are in a live conversation, here or where merges took them.
func (b *behind) endsLive(id string, mayBeMissing bool) (bool, error) {
	seen := map[string]bool{}
	for !seen[id] {
		if b.marked[id].Exists {
			return false, nil
		}
		if !b.rows[id].Exists {
			return mayBeMissing && len(seen) == 0, nil
		}
		seen[id] = true
		into, err := mergedInto(b.rows[id].Fields)
		if err != nil {
			return false, err
		}
		if into == "" {
			return !playback.Truthy(b.rows[id].Fields["deleted"]), nil
		}
		id = into
	}
	return false, nil
}

// mergedIn reports whether a merge, and not the owner, removed what holder was made from.
func (b *behind) mergedIn(donor, holder string) (bool, error) {
	inFamily := func(id string) bool { return id == holder || slices.Contains(b.donors[holder], id) }
	seen := map[string]bool{}
	for id := donor; !seen[id]; {
		if id == holder {
			return true, nil
		}
		seen[id] = true
		// A merge names the conversation that holds the words now. The owner's marker names none.
		if marker := b.marked[id]; marker.Exists {
			into := playback.Text(marker.Fields["sync_merged_into"])
			return into != id && inFamily(into), nil
		}
		// A merge by hand removes its sources and leaves no marker.
		if !b.rows[id].Exists {
			return inFamily(id), nil
		}
		into, err := mergedInto(b.rows[id].Fields)
		if err != nil {
			return false, err
		}
		if into == "" {
			return inFamily(id) && !playback.Truthy(b.rows[id].Fields["deleted"]), nil
		}
		id = into
	}
	return false, nil
}

// mergedInto is the conversation a row was merged into, empty for none.
func mergedInto(row record) (string, error) {
	if !playback.Truthy(row["sync_merged_into"]) {
		return "", nil
	}
	into, ok := row["sync_merged_into"].(string)
	if !ok || !docstore.StorableID(into) {
		return "", errHidden
	}
	return into, nil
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
