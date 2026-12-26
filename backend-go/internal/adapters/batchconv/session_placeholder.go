package batchconv

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Mirrors ENRICHMENT_MAX_AGE_HOURS in backend/config/enrichment.py.
const summaryRepairWindow = 72 * time.Hour

// V3Waker asks for one v3 builder pass. It uses the capability only during the call.
type V3Waker func(context.Context, queue.Admitting, session.Session)

// completeFirstText moves this session's own placeholder to completed with its
// first text, as Python's projection does. Left processing, Python's crash sweep
// closes it as abandoned.
func completeFirstText(fields map[string]any, row session.Session, stored map[string]any, now time.Time) {
	if fields["has_content"] != true || row.Live || row.ConversationID != row.ID || !openPlaceholder(stored) {
		return
	}
	fields["status"] = "completed"
	if historicalUpload(row, now) {
		// Python parks a summary this old, so a debt here would never be paid.
		rules.SettleHistoricalSession(fields, stored)
		return
	}
	if summaryWaived(stored) || truthy(stored["user_title"]) || truthy(stored["user_overview"]) {
		return
	}
	// Home shows a completed row without notes only while a summary is owed.
	// The session outbox owns that summary, so the debt falls due after the
	// repair sweep's 72-hour window: a second summary cannot start mid-upload.
	pending := float64(now.UnixMicro()) / 1e6
	fields["summary_first_pending_at"], fields["summary_due_at"] = pending, pending+summaryRepairWindow.Seconds()
}

func historicalUpload(row session.Session, now time.Time) bool {
	return !row.Metadata.UntrustedCapture && rules.HistoricalCapture(partTime(row.CaptureStart), now)
}

// openPlaceholder recognizes a generated row still waiting for its first text,
// including one that Python's crash sweep closed while its audio waited.
func openPlaceholder(row map[string]any) bool {
	if truthy(row["has_content"]) {
		return false
	}
	decision := asMap(row["relevance_decision"])
	swept := row["status"] == "completed" && decision["trigger"] == "orphan_terminal" && decision["decided_by"] == "policy"
	return row["status"] == "processing" || swept
}

func userEdited(row map[string]any) bool {
	for _, key := range []string{"has_transcript_corrections", "user_title", "user_overview", "starred", "folder_user_set", "sync_relevance_user_kept", "has_photos"} {
		if truthy(row[key]) {
			return true
		}
	}
	return false
}

func geolocationFields(at *session.Geolocation) map[string]any {
	return map[string]any{
		"google_place_id": optional(at.GooglePlaceID), "latitude": at.Latitude, "longitude": at.Longitude,
		"address": optional(at.Address), "location_type": optional(at.LocationType),
		"captured_at": optional(at.CapturedAt), "capture_source": optional(at.CaptureSource),
		"accuracy": optional(at.Accuracy), "altitude": optional(at.Altitude),
	}
}

func optional[T any](v *T) any {
	if v == nil {
		return nil
	}
	return *v
}
