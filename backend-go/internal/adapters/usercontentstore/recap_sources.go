package usercontentstore

import (
	"context"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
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
		earlier, readErr := earlierRecapIDs(row)
		if readErr != nil {
			return readErr
		}
		sources := append(recapSources(row), earlier...)
		// An id that names no document names no conversation, as in Python.
		sources = slices.DeleteFunc(sources, func(id string) bool { return !docstore.StorableID(id) })
		slices.Sort(sources)
		gone, readErr := anyHidden(tx, c.Tenant(), slices.Compact(sources))
		if readErr == nil && gone {
			return usercontent.ErrMissing
		}
		return readErr
	})
	return row, err
}

// earlierRecapIDs lists the conversations behind the earlier recaps a recap was written from. The
// field holds a list of {"id": <document id>}. Anything else in it is an error, as in Python
// (shared_summary_source_gone, backend/database/conversation_sources.py).
func earlierRecapIDs(row record) ([]string, error) {
	stored := row["earlier_recap_refs"]
	if stored == nil {
		return nil, nil
	}
	refs, ok := stored.([]any)
	if !ok {
		return nil, docstore.ErrPath
	}
	ids := make([]string, 0, len(refs))
	for _, ref := range refs {
		id := playback.Text(playback.Map(ref)["id"])
		if !docstore.StorableID(id) {
			return nil, docstore.ErrPath
		}
		ids = append(ids, id)
	}
	return ids, nil
}

// recapSources lists each conversation the recap's own fields name, from those _summary_sources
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
	return ids
}
