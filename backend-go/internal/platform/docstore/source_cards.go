package docstore

import (
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// sourceCard is the state of one conversation without a marker. A record can outlive a
// conversation that left no marker, so an absent one withholds nothing.
type sourceCard struct{ visible, locked, absent bool }

// sourceReader caches what one SourceStates call has read. prepare reads in batches. The checks
// then walk each conversation on its own, so what else is in the call cannot change an answer.
type sourceReader struct {
	tx      TenantReadTx
	rule    SourceRule
	fields  []string
	checked map[string]bool     // IDs whose marker was read.
	marked  map[string]bool     // IDs with a marker: whether a merge left it.
	rows    map[string]Snapshot // Conversations and recordings without a marker.
	user    map[string]any      // The owner's document, once an untrusted capture needs it.
}

func newSourceReader(tx TenantReadTx, rule SourceRule) *sourceReader {
	fields := append(slices.Clone(rule.Fields), pairingFields()...)
	fields = append(fields, "id", "owner_uid", "deleted", "is_locked", "sync_merged_into", "sync_merged_from",
		"v3_claims_transferred_to", "deleted_spans", "send_blocked_spans", "v3_recording_ids", "claims",
		"_recovery_transcript_decoded")
	slices.Sort(fields)
	return &sourceReader{tx: tx, rule: rule, fields: slices.Compact(fields),
		checked: map[string]bool{}, marked: map[string]bool{}, rows: map[string]Snapshot{}}
}

// prepare reads the conversations, what they were merged into and their evidence.
func (r *sourceReader) prepare(ids []string) error {
	if err := r.loadMerged(ids); err != nil {
		return err
	}
	var aliases []string
	for _, row := range r.rows {
		if alias, ok := row.Fields["id"].(string); ok {
			aliases = append(aliases, alias)
		}
	}
	if err := r.mark(aliases); err != nil {
		return err
	}
	return r.prepareEvidence()
}

// mark reads the markers of the IDs that have not been checked yet.
func (r *sourceReader) mark(ids []string) error {
	ids = slices.DeleteFunc(slices.Clone(ids), func(id string) bool { return r.checked[id] || !StorableID(id) })
	slices.Sort(ids)
	ids = slices.Compact(ids)
	for chunk := range slices.Chunk(ids, 100) {
		markers, err := r.tx.GetMany(ConversationTombstones, chunk)
		if err != nil {
			return err
		}
		if len(markers) != len(chunk) {
			return errors.New("docstore: incomplete marker batch")
		}
		for i, marker := range markers {
			r.checked[chunk[i]] = true
			if marker.Exists {
				r.marked[chunk[i]] = keptByMerge(marker.Fields)
			}
		}
	}
	return nil
}

// load reads the markers of these IDs and the rows of those without one.
func (r *sourceReader) load(ids []string) error {
	if err := r.mark(ids); err != nil {
		return err
	}
	ids = slices.DeleteFunc(slices.Clone(ids), func(id string) bool {
		_, read := r.rows[id]
		_, marked := r.marked[id]
		return read || marked || !StorableID(id)
	})
	slices.Sort(ids)
	if ids = slices.Compact(ids); len(ids) == 0 {
		return nil
	}
	rows, err := r.tx.GetMasked("conversations", ids, r.fields)
	if err != nil {
		return err
	}
	for i, id := range ids {
		r.rows[id] = rows[i]
	}
	return nil
}

// loadMerged reads these IDs and then, one batch per hop, what they were merged into.
func (r *sourceReader) loadMerged(ids []string) error {
	for range maxMergeHops + 1 {
		if len(ids) == 0 {
			return nil
		}
		if err := r.load(ids); err != nil {
			return err
		}
		var next []string
		for _, id := range ids {
			fields := r.rows[id].Fields
			if into, ok := fields["sync_merged_into"].(string); ok && !r.checked[into] && !r.rule.Hidden(fields) {
				next = append(next, into)
			}
		}
		ids = next
	}
	return nil
}

// card mirrors _chat_views(derivatives=True) for one conversation without a marker. A merged
// conversation has the state of the one that now holds its words, which must exist.
func (r *sourceReader) card(id string) (sourceCard, error) {
	var card sourceCard
	seen := map[string]bool{}
	for {
		row := r.rows[id]
		if !row.Exists {
			card.absent = len(seen) == 0
			return card, nil
		}
		card.locked = card.locked || pyvalue.Truthy(row.Fields["is_locked"])
		target := row.Fields["sync_merged_into"]
		if !pyvalue.Truthy(target) {
			var err error
			card.visible, err = r.direct(id, row.Fields)
			return card, err
		}
		seen[id] = true
		into, ok := target.(string)
		if _, marked := r.marked[into]; !ok || marked || seen[into] || len(seen) > maxMergeHops || !r.redirects(id, row.Fields) {
			return card, nil
		}
		id = into
	}
}

// redirects reports whether a merged conversation may hand its records on to its target.
func (r *sourceReader) redirects(id string, row map[string]any) bool {
	stored, set := row["id"]
	return (!set || stored == id) && !r.refused(row)
}

func (r *sourceReader) refused(row map[string]any) bool {
	return !r.owned(row) || r.rule.Hidden(row) || pyvalue.Truthy(row["v3_claims_transferred_to"]) || cutRow(row)
}

func (r *sourceReader) owned(row map[string]any) bool {
	owner, set := row["owner_uid"]
	return !set || owner == r.tx.tx.owner
}

// cutRow reports whether part of the row's own time was deleted.
func cutRow(row map[string]any) bool {
	return pyvalue.Truthy(row["deleted_spans"]) || pyvalue.Truthy(row["send_blocked_spans"])
}

// direct reports whether a conversation that was not merged away is visible as a whole.
func (r *sourceReader) direct(id string, row map[string]any) (bool, error) {
	// A conversation may also have been deleted under the ID stored in it.
	if stored := row["id"]; pyvalue.Truthy(stored) {
		alias, text := stored.(string)
		if _, marked := r.marked[alias]; !text || !StorableID(alias) || marked {
			return false, nil
		}
	}
	if pyvalue.Truthy(row["deleted"]) || row["_recovery_transcript_decoded"] == false || r.refused(row) {
		return false, nil
	}
	if allowed, err := r.pairingAllows(row); err != nil || !allowed {
		return false, err
	}
	return r.whole(id, row)
}
