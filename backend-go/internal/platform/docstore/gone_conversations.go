package docstore

import (
	"maps"
	"slices"
)

// GoneConversations reports which of these conversations their owner deleted. It mirrors
// backend/database/live_sources.py: a merge names the conversation that took over the words, on the
// removed row or on its marker, and then that one decides. A merge can leave a marker without a target,
// so the row is asked too. An owner without any marker costs one read.
func (t TenantReadTx) GoneConversations(ids []string) (map[string]bool, error) {
	gone, now := map[string]bool{}, map[string]string{}
	for _, id := range ids {
		if StorableID(id) {
			now[id] = id
		}
	}
	if len(now) == 0 {
		return gone, nil
	}
	marked, err := t.ScanChildren(nil, GroupScan{Collection: "deleted_conversations", Fields: []string{"__name__"}, Limit: 1})
	if err != nil || len(marked) == 0 {
		return gone, err
	}
	for range maxMergeHops {
		keys := slices.Compact(slices.Sorted(maps.Values(now)))
		if len(keys) == 0 {
			break
		}
		removed, target, err := t.removals(keys)
		if err != nil {
			return nil, err
		}
		for id, key := range now {
			if next := target[key]; next != "" && next != key {
				now[id] = next
				continue
			}
			gone[id] = removed[key]
			delete(now, id)
		}
	}
	return gone, nil
}

// removals reports which conversations were removed, and the one that took over each merged one.
func (t TenantReadTx) removals(ids []string) (map[string]bool, map[string]string, error) {
	removed, target := map[string]bool{}, map[string]string{}
	for chunk := range slices.Chunk(ids, 100) {
		rows, err := t.GetMasked("conversations", chunk, []string{"id", "deleted", "sync_merged_into"})
		if err != nil {
			return nil, nil, err
		}
		markers, err := t.removalMarkers(chunk, rows)
		if err != nil {
			return nil, nil, err
		}
		for i, id := range chunk {
			row, marker := rows[i].Fields, markers[i]
			merged := markerTarget(marker.Fields)
			if merged == "" && row["deleted"] == true {
				merged = markerTarget(row)
			}
			target[id] = merged
			removed[id] = merged == "" && (marker.Exists || row["deleted"] == true)
		}
	}
	return removed, target, nil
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
