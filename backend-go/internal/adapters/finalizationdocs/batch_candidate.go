package finalizationdocs

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
)

// BatchCandidate projects only what the producer already read. It never
// authorizes payment, decodes a transcript or substitutes for the live claim.
func BatchCandidate(row, source map[string]any, wake finalization.BatchWake, now time.Time) string {
	b := batchSnapshot{row: row, source: source}
	switch {
	case !ordinarySessionSummary(row) || row["dormant"] != false || !b.matches(wake):
		return "other_obligation"
	case b.reserved(wake):
		return "reserved"
	case seconds(row, "lease_until").After(now) || field[string](row, "owner") != "":
		return "leased"
	case seconds(row, "due_at").IsZero() || seconds(row, "due_at").After(now):
		return "not_due"
	case source["smart_merge"] != nil || field[string](source, "sync_merged_into") != "":
		return "merge"
	case source["client_platform"] == "desktop" || source["has_photos"] == true || len(field[[]any](source, "photos")) != 0 || source["uses_custom_stt"] == true:
		return "profile"
	case !b.sourceEligible(wake, now):
		return "source_refused"
	}
	if _, pointer := source["transcript_segments"].(map[string]any); pointer {
		return "offloaded"
	}
	return "source_candidate"
}

func (b batchSnapshot) reserved(w finalization.BatchWake) bool {
	return b.row["go_batch_version"] == w.Version && b.row["version"] == w.Version && b.row["go_batch_notes_key"] != nil
}

// Check the wake before reading account or content. A reserved turn may
// recover across a token repair or rollback. Only unreserved jobs can
// return to Python. Never wait beyond the historical parking boundary.
func (b batchSnapshot) preflight(w finalization.BatchWake, now time.Time, admit bool) error {
	if b.reserved(w) {
		return nil
	}
	if !b.matches(w) {
		return finalization.ErrStale
	}
	if !admit {
		return b.handback(now)
	}
	due, pending := seconds(b.row, "due_at"), seconds(b.row, "first_pending_at")
	if due.After(now) && !seconds(b.row, "lease_until").After(now) && b.row["owner"] == nil && b.row["go_batch_notes_key"] == nil && !pending.IsZero() && !pending.After(now) && due.Before(pending.Add(72*time.Hour)) {
		return &finalization.BatchNotDueError{Delay: due.Sub(now)}
	}
	return nil
}
