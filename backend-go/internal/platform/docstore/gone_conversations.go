package docstore

import (
	"maps"
	"slices"
)

// GoneConversations reports which of these conversations may not be used again, and which have neither a
// row nor a marker. It mirrors backend/database/live_sources.py: a merge names the conversation that took
// over the words, on the removed row or on its marker, and then that one decides. A merge can leave a
// marker without a target, so the row is asked too. A recording that may be someone else's, and merges
// that can't be followed to an end, are gone as well. An owner without any of these costs three reads.
func (t TenantReadTx) GoneConversations(ids []string) (gone, missing map[string]bool, err error) {
	gone, missing = map[string]bool{}, map[string]bool{}
	now := map[string]string{}
	for _, id := range ids {
		if StorableID(id) {
			now[id] = id
		}
	}
	if len(now) == 0 {
		return gone, missing, nil
	}
	if check, err := t.hasUnusable(); err != nil || !check {
		return gone, missing, err
	}
	for range maxMergeHops {
		keys := slices.Compact(slices.Sorted(maps.Values(now)))
		if len(keys) == 0 {
			break
		}
		found, err := t.removals(keys)
		if err != nil {
			return nil, nil, err
		}
		for id, key := range now {
			at := found[key]
			gone[id] = gone[id] || at.removed
			if at.into != "" && at.into != key {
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
	return gone, missing, nil
}

// hasUnusable tells whether the owner has any deleted conversation, or one that may be someone else's.
func (t TenantReadTx) hasUnusable() (bool, error) {
	for _, scan := range []GroupScan{
		{Collection: "deleted_conversations"},
		{Collection: "conversations", Filters: []Filter{{Field: untrustedField, Operator: "==", Value: true}}},
		{Collection: "conversations", Filters: []Filter{{Field: "home_hidden_reason", Operator: "==", Value: untrustedReason}}},
	} {
		scan.Fields, scan.Limit = []string{"__name__"}, 1
		if rows, err := t.ScanChildren(nil, scan); err != nil || len(rows) > 0 {
			return true, err
		}
	}
	return false, nil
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

func (t TenantReadTx) removals(ids []string) (map[string]removal, error) {
	found := map[string]removal{}
	for chunk := range slices.Chunk(ids, 100) {
		rows, err := t.GetMasked("conversations", chunk, []string{"id", "deleted", "sync_merged_into", untrustedField, "home_hidden_reason"})
		if err != nil {
			return nil, err
		}
		markers, err := t.removalMarkers(chunk, rows)
		if err != nil {
			return nil, err
		}
		for i, id := range chunk {
			row, marker := rows[i].Fields, markers[i]
			merged := markerTarget(marker.Fields)
			if merged == "" && row["deleted"] == true {
				merged = markerTarget(row)
			}
			untrusted := row[untrustedField] == true || row["home_hidden_reason"] == untrustedReason
			found[id] = removal{
				removed: untrusted || merged == "" && (marker.Exists || row["deleted"] == true),
				missing: merged == "" && !marker.Exists && !rows[i].Exists,
				into:    merged,
			}
		}
	}
	return found, nil
}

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
