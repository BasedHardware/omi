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
		var next []string
		for chunk := range slices.Chunk(ids, 100) {
			merged, gone, err := mergedInto(tx, chunk)
			if err != nil || gone {
				return gone, err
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
	markers, err := tx.GetMany("deleted_conversations", ids)
	if err != nil {
		return nil, false, err
	}
	// A marker left by a merge counts too: it names the source, not the survivor.
	if slices.ContainsFunc(markers, func(m docstore.Snapshot) bool { return m.Exists }) {
		return nil, true, nil
	}
	rows, err := tx.GetMasked("conversations", ids, []string{"deleted", "sync_merged_into", "pre_pairing_quarantined", "home_hidden_reason"})
	if err != nil {
		return nil, false, err
	}
	for _, row := range rows {
		if into, ok := row.Fields["sync_merged_into"].(string); ok && into != "" {
			merged = append(merged, into)
		} else if !row.Exists || row.Fields["deleted"] == true || playback.Quarantined(row.Fields) {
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
			if !ok {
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

// Owner reads check deletion markers without requiring live source documents.
func visibleRecaps(tx *docstore.Tx, parent docstore.Ref, owner string, rows []record) ([]record, error) {
	var refs []docstore.Ref
	byID := map[string]docstore.Ref{}
	sources := make([][]string, len(rows))
	for i, row := range rows {
		sources[i] = recapSources(row)
		for _, id := range sources[i] {
			if _, ok := byID[id]; ok {
				continue
			}
			ref, err := child(owner, "deleted_conversations", id)
			if err != nil {
				return nil, err
			}
			byID[id] = ref
			refs = append(refs, ref)
		}
	}
	if len(refs) == 0 {
		return rows, nil
	}
	if len(refs) >= 10 {
		probe, err := tx.ScanChildren(parent, docstore.GroupScan{Collection: "deleted_conversations", Fields: []string{"__name__"}, Limit: 1})
		if err != nil || len(probe) == 0 {
			return rows, err
		}
	}
	gone, err := tx.ExistingChildren(parent, "deleted_conversations", refs)
	if err != nil {
		return nil, err
	}
	kept := rows[:0]
	for i, row := range rows {
		if !slices.ContainsFunc(sources[i], func(id string) bool { _, ok := gone[byID[id]]; return ok }) {
			kept = append(kept, row)
		}
	}
	return kept, nil
}

// Recap reads one owner-scoped recap.
func (s *Store) Recap(ctx context.Context, c apix.Call, id string) (usercontent.Record, error) {
	owner := c.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, err
	}
	ref, err := child(owner, recaps, id)
	if err != nil {
		return nil, usercontent.ErrMissing
	}
	var row record
	err = s.docs.FencedRead(ctx, c, owner, func(tx *docstore.Tx) error {
		var e error
		row, e = get(tx, ref)
		if e != nil {
			return e
		}
		if hiddenRecap(row) {
			return usercontent.ErrMissing
		}
		visible, e := visibleRecaps(tx, parent, owner, []record{row})
		if e != nil {
			return e
		}
		if len(visible) == 0 {
			return usercontent.ErrMissing
		}
		projected, ok := recapProjection(row, false)
		if !ok {
			return usercontent.ErrRecap
		}
		refreshLearning(tx, parent, owner, []record{projected})
		row = projected
		return nil
	})
	if err != nil {
		return nil, err
	}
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
