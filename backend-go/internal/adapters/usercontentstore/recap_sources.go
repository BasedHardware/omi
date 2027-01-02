package usercontentstore

import (
	"context"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// sharedRecap reads a shared recap and its sources in one snapshot. One source that is gone hides
// the whole recap: the headline and overview mix every source.
func (s *Store) sharedRecap(ctx context.Context, c docstore.Live, id string) (record, error) {
	var row record
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		found, readErr := tx.Get([]string{recaps, id}, &row)
		if errors.Is(readErr, docstore.ErrPath) || readErr == nil && !found {
			return usercontent.ErrMissing
		}
		if readErr != nil {
			return readErr
		}
		// _is_hidden_daily_summary (backend/database/daily_summaries.py:49-50): a hidden recap is
		// answered as one that does not exist, even when a marker read would fail.
		if row["visibility"] != "shared" || playback.Quarantined(row) || row["hidden"] == true {
			return usercontent.ErrMissing
		}
		gone, readErr := sourceGone(tx, recapSources(row))
		if readErr == nil && gone {
			return usercontent.ErrMissing
		}
		return readErr
	})
	return row, err
}

// sourceGone reports whether one of these conversations has a deletion marker, is hidden or is no
// longer stored. A merge by hand removes its sources without a marker. An automatic one points a
// source at the conversation that holds its words now, so that conversation is checked instead.
func sourceGone(tx docstore.TenantReadTx, ids []string) (bool, error) {
	seen := make(map[string]bool)
	for len(ids) > 0 {
		gone, err := recapMarkers(tx, ids, nil)
		if err != nil || len(gone) > 0 {
			return len(gone) > 0, err
		}
		var next []string
		for chunk := range slices.Chunk(ids, 100) {
			merged, missing, readErr := mergedInto(tx, chunk)
			if readErr != nil || missing {
				return missing, readErr
			}
			next = append(next, merged...)
			for _, id := range chunk {
				seen[id] = true
			}
		}
		slices.Sort(next)
		ids = slices.DeleteFunc(slices.Compact(next), func(id string) bool { return seen[id] })
	}
	return false, nil
}

// mergedInto lists the conversations that now hold the words of these, or reports that one is gone.
func mergedInto(tx docstore.TenantReadTx, ids []string) (merged []string, gone bool, err error) {
	rows, err := tx.GetMasked("conversations", ids, append(playback.WithdrawalReadFields(), "deleted", "sync_merged_into", "pre_pairing_quarantined", "home_hidden_reason"))
	if err != nil {
		return nil, false, err
	}
	for _, row := range rows {
		if into, ok := row.Fields["sync_merged_into"].(string); ok && into != "" {
			merged = append(merged, into)
		} else if !row.Exists || row.Fields["deleted"] == true || playback.Quarantined(row.Fields) || playback.Withdrawn(row.Fields) {
			return nil, true, nil
		}
	}
	return merged, false, nil
}

// recapSources lists each conversation a recap names once, from the fields _summary_sources
// (backend/database/conversation_sources.py) reads, private ones included.
func recapSources(row record) []string {
	var ids []string
	for _, source := range []struct{ list, field string }{
		{"conversation_refs", "id"},
		{"highlights", "conversation_ids"},
		{"action_items", "source_conversation_id"},
		{"unresolved_questions", "conversation_id"},
		{"decisions_made", "conversation_id"},
		{"knowledge_nuggets", "conversation_id"},
		{"locations", "conversation_id"},
	} {
		items, ok := row[source.list].([]any)
		if !ok {
			continue
		}
		for _, item := range items {
			fields, ok := item.(record)
			if !ok {
				continue
			}
			values, ok := fields[source.field].([]any)
			if !ok && source.field != "conversation_ids" {
				values = []any{fields[source.field]}
			}
			for _, value := range values {
				if id, ok := value.(string); ok && id != "" {
					ids = append(ids, id)
				}
			}
		}
	}
	slices.Sort(ids)
	return slices.Compact(ids)
}

func hiddenRecap(row record) bool { return playback.Quarantined(row) || row["hidden"] == true }

// visible_records(summaries=True) uses deleted_ids for owner reads.
// Any marker hides the recap, even during a merge or while the raw row still exists.
func visibleRecaps(tx docstore.TenantReadTx, rows []record, budget *int) ([]record, error) {
	sources := make([][]string, len(rows))
	var ids []string
	for i, row := range rows {
		sources[i] = recapSources(row)
		ids = append(ids, sources[i]...)
	}
	slices.Sort(ids)
	gone, err := recapMarkers(tx, slices.Compact(ids), budget)
	if err != nil {
		return nil, errors.Join(usercontent.ErrRecapSources, err)
	}
	kept := rows[:0]
	for i, row := range rows {
		if !slices.ContainsFunc(sources[i], func(id string) bool { return gone[id] }) {
			kept = append(kept, row)
		}
	}
	return kept, nil
}

// Only the owner list passes a budget. Reserve every ID in a group even
// though Firestore bills a sparse query for just its hits (at least one).
func recapMarkers(tx docstore.TenantReadTx, ids []string, budget *int) (map[string]bool, error) {
	if slices.ContainsFunc(ids, func(id string) bool { return !docstore.StorableID(id) }) {
		return nil, docstore.ErrPath
	}
	gone := map[string]bool{}
	if len(ids) >= 10 && (budget == nil || *budget > len(ids)) {
		if budget != nil {
			*budget--
		}
		probe, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: "deleted_conversations", Fields: []string{"__name__"}, Limit: 1})
		if err != nil || len(probe) == 0 {
			return gone, err
		}
	}
	grouped := budget != nil && len(ids) >= 10
	size := 100
	if grouped {
		size = 30
	}
	for batch := range slices.Chunk(ids, size) {
		markers, err := readRecapMarkers(tx, batch, budget, grouped)
		if err != nil {
			return nil, err
		}
		for i, marker := range markers {
			if marker.Exists {
				gone[batch[i]] = true
			}
		}
	}
	return gone, nil
}

func readRecapMarkers(tx docstore.TenantReadTx, ids []string, budget *int, grouped bool) ([]docstore.Snapshot, error) {
	if budget != nil {
		*budget -= len(ids)
		if *budget < 0 {
			return nil, usercontent.ErrRecapSources
		}
	}
	if grouped {
		return tx.GetMasked("deleted_conversations", ids, []string{"id"})
	}
	return tx.GetMany("deleted_conversations", ids)
}

// Recap reads one owner-scoped recap.
func (s *Store) Recap(ctx context.Context, c apix.Call, id string) (usercontent.Record, error) {
	var row record
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		found, readErr := tx.Get([]string{recaps, id}, &row)
		if errors.Is(readErr, docstore.ErrPath) || readErr == nil && (!found || hiddenRecap(row)) {
			return usercontent.ErrMissing
		}
		if readErr != nil {
			return readErr
		}
		visible, readErr := visibleRecaps(tx, []record{row}, nil)
		if readErr != nil {
			return readErr
		}
		if len(visible) == 0 {
			return usercontent.ErrMissing
		}
		projected, ok := ownerRecap.project(row)
		if !ok {
			return usercontent.ErrRecap
		}
		row = projected
		return nil
	})
	if err != nil {
		return nil, err
	}
	s.refreshLearning(ctx, c, []record{row})
	return row, nil
}

func coordinate(value any) any {
	switch n := value.(type) {
	case int64:
		return apix.Float(n)
	case float64:
		return apix.Float(n)
	}
	return nil
}
