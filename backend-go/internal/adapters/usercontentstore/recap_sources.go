package usercontentstore

import (
	"context"
	"errors"
	"path"
	"slices"
	"time"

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
		named, readable := recapSources(row)
		if !readable {
			return usercontent.ErrMissing
		}
		sources := slices.Concat(named, earlier)
		slices.Sort(sources)
		gone, readErr := anyHidden(tx, c.Tenant(), slices.Compact(sources))
		refs, listed := row["conversation_refs"].([]any)
		if readErr == nil && !gone && (!listed || len(refs) == 0) {
			gone, readErr = deletedDay(tx, row)
		}
		if readErr == nil && gone {
			return usercontent.ErrMissing
		}
		return readErr
	})
	return row, err
}

// The limits of without_deleted_days (backend/database/daily_summaries.py).
const (
	recapWritingTime   = time.Hour
	maxDeletionRecords = 500
)

// deletedDay reports whether a recap that doesn't list its conversations can hold words of one that was
// deleted after it was written. The oracle is without_deleted_days (backend/database/daily_summaries.py).
func deletedDay(tx docstore.TenantReadTx, row record) (bool, error) {
	written, known := playback.StoredInstant(row["created_at"])
	query := docstore.Stream{
		Collection: "deleted_conversations", Limit: maxDeletionRecords,
		Fields: append([]string{
			"deleted_at", "started_at", "created_at", "has_merged_sources", "sync_merged_into", "kept_by_merge", "conversation_id",
		}, ownerDeletedFields()...),
	}
	if known {
		query.Filters = []docstore.Filter{{Field: "deleted_at", Operator: ">=", Value: written.Add(-recapWritingTime)}}
	}
	// It doesn't store its time zone: the day goes from UTC+14 to UTC-12.
	day, err := time.Parse("2006-1-2", playback.Text(row["date"]))
	first, end := day.Add(-14*time.Hour), day.Add(36*time.Hour)
	records, covered := 0, false
	readErr := tx.StreamChildren(query, func(found docstore.ScanRow) (bool, error) {
		records++
		started, dated := playback.StoredInstant(found.Fields["started_at"])
		created, _ := playback.StoredInstant(found.Fields["created_at"])
		within := func(at time.Time) bool { return !at.IsZero() && !at.Before(first) && at.Before(end) }
		// A merge keeps the words in another conversation. A record without a start can be of any day.
		// A marker that doesn't say for sure where counts as a deletion.
		merged := playback.Truthy(found.Fields["sync_merged_into"]) && !ownerDeleted(found.Fields) &&
			!unclearMerge(found.Fields, path.Base(found.Path))
		covered = covered || !merged &&
			(err != nil || !dated || playback.Truthy(found.Fields["has_merged_sources"]) || within(started) || within(created))
		return false, nil
	})
	return covered || records == maxDeletionRecords, readErr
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

// recapSources lists each conversation the recap's own fields name, private ones included. It is false for
// a recap that doesn't say for sure where its entries came from: summary_sources_readable
// (backend/database/conversation_sources.py) has the same rule.
func recapSources(row record) (ids []string, readable bool) {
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
		if !ok && row[source.list] != nil {
			return nil, false
		}
		for _, item := range items {
			fields, ok := item.(record)
			if !ok {
				return nil, false
			}
			named, ok := entrySources(fields[source.field], source.field)
			if !ok {
				return nil, false
			}
			ids = append(ids, named...)
		}
	}
	return ids, true
}

// entrySources lists the conversations one entry names in a field. Only conversation_refs has to name one.
func entrySources(value any, field string) (ids []string, readable bool) {
	values, several := value.([]any)
	if value != nil && several != (field == "conversation_ids") {
		return nil, false
	}
	if !several {
		values = []any{value}
	}
	for _, value := range values {
		id, ok := value.(string)
		if nothing := value == nil || ok && id == ""; nothing && field != "id" {
			continue
		}
		if !ok || !docstore.StorableID(id) {
			return nil, false
		}
		ids = append(ids, id)
	}
	return ids, true
}
