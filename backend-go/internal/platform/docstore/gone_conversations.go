package docstore

import (
	"maps"
	"slices"
	"strings"
	"time"
)

// GoneConversations reports which of these conversations may not be used again, and which have neither a
// row nor a marker. It mirrors backend/database/live_sources.py: a merge names the conversation that took
// over the words, on the removed row or on its marker, and then that one decides. A merge can leave a
// marker without a target, so the row is asked too. A merge by hand removes the row and can leave nothing;
// then only the merged conversation names its sources. A recording that may be someone else's, and merges
// that can't be followed to an end, are gone as well.
//
// All of them were still there at since. If nothing was removed after it and no recording is set aside, none
// of them is looked at, which costs three reads. The zero time looks at them in any case.
func (t TenantReadTx) GoneConversations(ids []string, since time.Time) (gone, missing map[string]bool, err error) {
	gone, missing = map[string]bool{}, map[string]bool{}
	now := map[string]string{}
	for _, id := range ids {
		if StorableID(id) {
			now[id] = id
		}
	}
	look := len(now) > 0
	if look && !since.IsZero() {
		look, err = t.removedSince(since)
	}
	if err != nil || !look {
		return gone, missing, err
	}
	return gone, missing, t.follow(now, gone, missing)
}

// follow fills gone and missing. now holds for each id the conversation that has its words now.
func (t TenantReadTx) follow(now map[string]string, gone, missing map[string]bool) error {
	marked, err := t.ScanChildren(nil, GroupScan{Collection: "deleted_conversations", Fields: []string{"__name__"}, Limit: 1})
	if err != nil {
		return err
	}
	for range maxMergeHops {
		keys := slices.Compact(slices.Sorted(maps.Values(now)))
		if len(keys) == 0 {
			break
		}
		found, err := t.removals(keys, len(marked) > 0)
		if err != nil {
			return err
		}
		for id, key := range now {
			at := found[key]
			gone[id] = gone[id] || at.removed
			if at.into == key {
				gone[id] = true // It can't be followed to an end.
			} else if at.into != "" {
				now[id] = at.into
				continue
			}
			missing[id] = at.missing
			delete(now, id)
		}
	}
	for id := range now {
		gone[id] = true // Too many merges, or a circle.
	}
	return nil
}

// automaticRecords mark what the server removed on its own, see backend/database/recent_removals.py: a merge
// keeps the words under another conversation, and an empty recording never had any.
func automaticRecords() []string {
	return []string{
		"sync_merged_into", "kept_by_merge", "empty_recording", "absorbed_by_refinement",
		"removed_by_backfill_rederive", "retired_by_repair", "removed_by_undo",
	}
}

// removedSince reports whether the owner removed a conversation at or after since, or that can't be told in
// maxRecords reads, or has a recording that may be someone else's.
func (t TenantReadTx) removedSince(since time.Time) (bool, error) {
	const maxRecords = 20
	records, err := t.ScanChildren(nil, GroupScan{
		Collection: "deleted_conversations", Fields: automaticRecords(), Limit: maxRecords,
		Filters: []Filter{{Field: "deleted_at", Operator: ">=", Value: since}},
		Orders:  []ScanOrder{{Field: "deleted_at"}},
	})
	if err != nil {
		return false, err
	}
	if len(records) == maxRecords || slices.ContainsFunc(records, func(r ScanRow) bool { return !automatic(r.Fields) }) {
		return true, nil
	}
	for _, mark := range []Filter{
		{Field: untrustedField, Operator: "==", Value: true},
		{Field: "home_hidden_reason", Operator: "==", Value: untrustedReason},
	} {
		rows, err := t.ScanChildren(nil, GroupScan{
			Collection: "conversations", Fields: []string{"__name__"}, Limit: 1, Filters: []Filter{mark},
		})
		if err != nil || len(rows) > 0 {
			return true, err
		}
	}
	return false, nil
}

func automatic(record map[string]any) bool {
	return slices.ContainsFunc(automaticRecords(), func(field string) bool {
		value := record[field]
		return value != nil && value != false && value != ""
	})
}

// What marks a recording that may be someone else's, see backend/models/pre_pairing_quarantine.py.
const (
	untrustedField  = "pre_pairing_quarantined"
	untrustedReason = "pre_account_untrusted_capture"
)

type removal struct {
	removed, missing bool
	into             string // The conversation that took over a merged one.
}

func (t TenantReadTx) removals(ids []string, marked bool) (map[string]removal, error) {
	found := map[string]removal{}
	var lost []string // Gone, and nothing says that its owner did it.
	for chunk := range slices.Chunk(ids, 100) {
		rows, err := t.GetMasked("conversations", chunk, []string{"id", "deleted", "sync_merged_into", untrustedField, "home_hidden_reason"})
		if err != nil {
			return nil, err
		}
		markers := make([]Snapshot, len(chunk))
		if marked {
			if markers, err = t.removalMarkers(chunk, rows); err != nil {
				return nil, err
			}
		}
		for i, id := range chunk {
			at := judge(rows[i], markers[i])
			if found[id] = at; at.into == "" && !rows[i].Exists && (!markers[i].Exists || markers[i].Fields["kept_by_merge"] == true) {
				lost = append(lost, id)
			}
		}
	}
	into, err := t.mergedByHand(lost)
	if err != nil {
		return nil, err
	}
	for id, merged := range into {
		found[id] = removal{into: merged}
	}
	return found, nil
}

// judge tells from its row and its marker what happened to one conversation.
func judge(stored, marker Snapshot) removal {
	row := stored.Fields
	merged := markerTarget(marker.Fields)
	if merged == "" && row["deleted"] == true {
		merged = markerTarget(row)
	}
	untrusted := row[untrustedField] == true || row["home_hidden_reason"] == untrustedReason
	return removal{
		removed: untrusted || merged == "" && (marker.Exists || row["deleted"] == true),
		missing: merged == "" && !marker.Exists && !stored.Exists,
		into:    merged,
	}
}

// mergedByHand finds for each id the conversation that lists it as a source, a deleted one only if no other does.
func (t TenantReadTx) mergedByHand(ids []string) (map[string]string, error) {
	into, deleted := map[string]string{}, map[string]string{}
	for chunk := range slices.Chunk(ids, 30) { // As many as one filter takes.
		for _, field := range []string{"source_conversation_ids", "earlier_source_ids", "joined_source_ids"} {
			path := "external_data.merge_metadata." + field
			rows, err := t.ScanChildren(nil, GroupScan{
				Collection: "conversations", Fields: []string{"deleted", path}, Limit: 100,
				Filters: []Filter{{Field: path, Operator: "array-contains-any", Value: chunk}},
			})
			if err != nil {
				return nil, err
			}
			for _, row := range rows {
				target := into
				if row.Fields["deleted"] == true {
					target = deleted
				}
				addSources(target, chunk, mergeSources(row.Fields, field), lastSegment(row.Path))
			}
		}
	}
	maps.Copy(deleted, into)
	return deleted, nil
}

func addSources(into map[string]string, wanted []string, sources []any, holder string) {
	for _, id := range wanted {
		if id != holder && slices.Contains(sources, any(id)) {
			into[id] = holder
		}
	}
}

func mergeSources(row map[string]any, field string) []any {
	if external, ok := row["external_data"].(map[string]any); ok {
		if merge, ok := external["merge_metadata"].(map[string]any); ok {
			if sources, ok := merge[field].([]any); ok {
				return sources
			}
		}
	}
	return nil
}

func lastSegment(path string) string { return path[strings.LastIndex(path, "/")+1:] }

// removalMarkers reads the marker of each row, which can also carry the id that the row stores.
func (t TenantReadTx) removalMarkers(ids []string, rows []Snapshot) ([]Snapshot, error) {
	stored := slices.Clone(ids)
	for i, row := range rows {
		if id, ok := row.Fields["id"].(string); ok && StorableID(id) {
			stored[i] = id
		}
	}
	found, err := t.GetMany("deleted_conversations", slices.Concat(ids, stored))
	if err != nil {
		return nil, err
	}
	markers := found[:len(ids)]
	for i := range markers {
		if !markers[i].Exists {
			markers[i] = found[len(ids)+i]
		}
	}
	return markers, nil
}

func markerTarget(fields map[string]any) string {
	if id, ok := fields["sync_merged_into"].(string); ok && StorableID(id) {
		return id
	}
	return ""
}
