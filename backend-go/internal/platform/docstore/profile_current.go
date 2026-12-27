package docstore

import (
	"errors"
	"maps"
	"strings"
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
	// The person's own text, kept next to one that was made from it.
	profileUserText = "user_text"
	// What the Mac puts between the profile it read and new insights, and how long finding those can take.
	explorationSeparator = "\n\n--- File Exploration Insights ---\n"
	explorationTakes     = time.Hour
)

// automaticMarkers name the records the server writes on its own, which removed no words.
func automaticMarkers() []string {
	return []string{
		"sync_merged_into", "kept_by_merge", "empty_recording", "absorbed_by_refinement",
		"removed_by_backfill_rederive", "retired_by_repair", "removed_by_undo",
	}
}

// CurrentProfile returns the owner's generated AI profile, or nil when a conversation was deleted
// after its sources were read. It mirrors current_profile in backend/database/ai_profile_current.py:
// the person's own edit stays and comes back when a text made from it ends, and a text from an app,
// whose sources have no known time, lasts until the first deletion. A failed read is an error, so the
// profile is never served unchecked.
func (t TenantReadTx) CurrentProfile(profile map[string]any) (map[string]any, error) {
	text, ok := profile["profile_text"].(string)
	if !ok || text == "" || profile["source"] == "user_edit" {
		return profile, nil
	}
	deleted, err := t.deletedSince(profileWindow(profile))
	if err != nil {
		return nil, err
	}
	if !deleted {
		current := maps.Clone(profile)
		delete(current, profileUserText)
		return current, nil
	}
	var current map[string]any
	if own := ProfileUserText(profile); own != "" {
		current = map[string]any{"profile_text": own, "source": "user_edit", "generated_at": profile["generated_at"]}
	}
	return current, nil
}

// profileWindow tells from which stamp on a deletion ends this text, and since when the database must
// have stored it.
func profileWindow(profile map[string]any) (since, committed time.Time) {
	source := profile["source"]
	if source == "backend" || source == "exploration" {
		if at, known := profileTime(profile["sources_read_at"]); known {
			return at.Add(-profileStampMargin), at
		}
	}
	if source == "backend" {
		if at, known := profileTime(profile["refreshed_at"]); known {
			return at.Add(-profileClockMargin), time.Time{}
		}
	}
	return time.Time{}, time.Time{}
}

// ProfileUserText returns what the person wrote themselves, also while a text made from it is stored.
func ProfileUserText(profile map[string]any) string {
	key := profileUserText
	if profile["source"] == "user_edit" {
		key = "profile_text"
	}
	return trimmed(profile[key])
}

// trimmed is a stored text without space around it. Anything else counts as no text.
func trimmed(value any) string {
	text, ok := value.(string)
	if !ok {
		return ""
	}
	return strings.TrimSpace(text)
}

// SetProfileText puts a new text and its source into a stored profile. The person's own text stays next
// to one an app or the server made from it.
func SetProfileText(profile map[string]any, text, source any, now time.Time) {
	own := ProfileUserText(profile)
	var at time.Time
	known := false
	if source == "exploration" {
		at, known = explorationReadAt(text, profile, now)
	}
	for _, key := range []string{"source_memory_ids", "sources_read_at", profileUserText} {
		delete(profile, key)
	}
	profile["profile_text"], profile["source"] = text, source
	if own != "" && source != "user_edit" {
		profile[profileUserText] = own
	}
	if known {
		profile["sources_read_at"] = at.UTC().Format(time.RFC3339Nano)
	}
}

// explorationReadAt tells since when a deletion can concern a text the Mac made from the profile it read
// and new insights. It is unknown if the text it built on is not the stored one or the person's own.
func explorationReadAt(value any, stored map[string]any, now time.Time) (time.Time, bool) {
	at := now.Add(-explorationTakes)
	text, ok := value.(string)
	base, _, built := strings.CutLast(text, explorationSeparator)
	if !ok || !built {
		return at, true
	}
	base = strings.TrimSpace(base)
	if base == "" {
		return time.Time{}, false
	}
	if stored["source"] == "user_edit" || !strings.HasPrefix(trimmed(stored["profile_text"]), base) {
		return at, strings.HasPrefix(ProfileUserText(stored), base)
	}
	// Also right for a text that a deletion has ended: the same deletion then ends the new one.
	since, read := profileWindow(stored)
	if read.IsZero() {
		read = since
	}
	if read.Before(at) {
		at = read
	}
	return at, !read.IsZero()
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
