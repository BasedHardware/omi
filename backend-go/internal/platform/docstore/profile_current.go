package docstore

import (
	"errors"
	"time"

	"google.golang.org/api/iterator"
)

const (
	// Clocks differ between servers, and a deletion is stamped just before it commits.
	profileClockMargin = 10 * time.Second
	// With the database's own time of commit the stamp only narrows the query, so it can be far off.
	profileStampMargin = 10 * time.Minute
	// More automatic records than this in a row count as a deletion.
	maxProfileMarkers = 200
)

// automaticMarkers name the records the server writes on its own, which removed no words.
func automaticMarkers() []string {
	return []string{
		"sync_merged_into", "empty_recording", "absorbed_by_refinement", "removed_by_backfill_rederive",
		"retired_by_repair", "removed_by_undo",
	}
}

// CurrentProfile returns the owner's generated AI profile, or nil when a conversation was deleted
// after its sources were read. It mirrors current_profile in backend/database/ai_profile_current.py:
// the person's own edit stays, and a text from an app, whose sources have no known time, lasts until
// the first deletion. A failed read is an error, so the profile is never served unchecked.
func (t TenantReadTx) CurrentProfile(profile map[string]any) (map[string]any, error) {
	text, ok := profile["profile_text"].(string)
	if !ok || text == "" || profile["source"] == "user_edit" {
		return profile, nil
	}
	var since, committed time.Time
	if profile["source"] == "backend" {
		if at, known := profileTime(profile["sources_read_at"]); known {
			since, committed = at.Add(-profileStampMargin), at
		} else if at, known := profileTime(profile["refreshed_at"]); known {
			since = at.Add(-profileClockMargin)
		}
	}
	deleted, err := t.deletedSince(since, committed)
	if err != nil || deleted {
		return nil, err
	}
	return profile, nil
}

// deletedSince reports whether the owner deleted a conversation at or after since, or ever when it is
// zero. Records the database had stored before committed don't count.
func (t TenantReadTx) deletedSince(since, committed time.Time) (bool, error) {
	scan := GroupScan{Collection: "deleted_conversations", Limit: maxProfileMarkers, Fields: automaticMarkers()}
	if !since.IsZero() {
		scan.Filters = []Filter{{Field: "deleted_at", Operator: ">=", Value: since}}
		scan.Orders = []ScanOrder{{Field: "deleted_at"}}
	}
	parent, err := Doc("users", t.tx.owner)
	if err != nil {
		return false, err
	}
	query, err := childScanQuery(t.tx.store.client, parent, scan)
	if err != nil {
		return false, err
	}
	// Read here, not through ScanChildrenEach: only the snapshot has the time the record was stored.
	rows := t.tx.tx.Documents(query)
	defer rows.Stop()
	for read := 0; ; read++ {
		marker, err := rows.Next()
		if errors.Is(err, iterator.Done) {
			return read == maxProfileMarkers, nil
		}
		if err != nil {
			return false, classifyMarkerRead(err)
		}
		if !marker.CreateTime.Before(committed) && !automatic(marker.Data()) {
			return true, nil
		}
	}
}

func automatic(marker map[string]any) bool {
	for _, field := range automaticMarkers() {
		if value := marker[field]; value == true || (field == "sync_merged_into" && value != nil && value != "") {
			return true
		}
	}
	return false
}

// profileTime accepts the ISO text Python stores, with or without an offset (UTC).
func profileTime(value any) (time.Time, bool) {
	text, ok := value.(string)
	if !ok {
		return time.Time{}, false
	}
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05.999999999"} {
		if at, err := time.Parse(layout, text); err == nil {
			return at, true
		}
	}
	return time.Time{}, false
}
