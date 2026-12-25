package usercontentstore

import (
	"context"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// sharedRecap reads a shared recap and the deletion markers of its sources in one snapshot. One
// deleted source hides the whole recap, as visible_records does
// (backend/database/conversation_sources.py): the headline and overview mix every source.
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
		for chunk := range slices.Chunk(recapSources(row), 100) {
			markers, markerErr := tx.GetMany("deleted_conversations", chunk)
			if markerErr != nil {
				return markerErr
			}
			// A marker left by a merge hides the recap too: it names the source, not the survivor.
			if slices.ContainsFunc(markers, func(m docstore.Snapshot) bool { return m.Exists }) {
				return usercontent.ErrMissing
			}
		}
		return nil
	})
	return row, err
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
