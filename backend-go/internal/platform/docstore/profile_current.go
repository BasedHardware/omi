package docstore

import "time"

// Clocks differ between servers, and a deletion is stamped just before it commits.
const profileClockMargin = 10 * time.Second

// More automatic records than this in a row count as a deletion.
const maxProfileMarkers = 50

// CurrentProfile returns the owner's generated AI profile, or nil when a conversation was deleted
// after its sources were read. It mirrors usable_profile in backend/database/ai_profile_current.py:
// the person's own edit stays, and a merge or an empty recording removed no words. A failed read is
// an error, so the profile is never served unchecked.
func (t TenantReadTx) CurrentProfile(profile map[string]any) (map[string]any, error) {
	text, ok := profile["profile_text"].(string)
	if !ok || text == "" || profile["source"] == "user_edit" {
		return profile, nil
	}
	written, known := profileWritten(profile["refreshed_at"])
	deleted, err := t.deletedSince(written, known)
	if err != nil || deleted {
		return nil, err
	}
	return profile, nil
}

// deletedSince reports whether the owner deleted a conversation at or after written, or ever when
// that time is not known.
func (t TenantReadTx) deletedSince(written time.Time, known bool) (bool, error) {
	scan := GroupScan{
		Collection: "deleted_conversations", Limit: maxProfileMarkers,
		Fields: []string{"sync_merged_into", "empty_recording"},
	}
	if known {
		scan.Filters = []Filter{{Field: "deleted_at", Operator: ">=", Value: written.Add(-profileClockMargin)}}
		scan.Orders = []ScanOrder{{Field: "deleted_at"}}
	}
	markers, err := t.ScanChildren(nil, scan)
	if err != nil {
		return false, err
	}
	if len(markers) == maxProfileMarkers {
		return true, nil
	}
	for _, marker := range markers {
		merged, ok := marker.Fields["sync_merged_into"].(string)
		if (!ok || merged == "") && marker.Fields["empty_recording"] != true {
			return true, nil
		}
	}
	return false, nil
}

// profileWritten accepts the ISO text Python stores, with or without an offset (UTC).
func profileWritten(value any) (time.Time, bool) {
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
