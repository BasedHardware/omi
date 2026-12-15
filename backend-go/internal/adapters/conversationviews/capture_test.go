package conversationviews

import (
	"encoding/json"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// listWire renders one list page as the route does, for shapes the route leaves to Python.
func listWire(t *testing.T, s *Store, owner string, f conversations.Filter) []map[string]any {
	t.Helper()
	page, err := s.List(t.Context(), apitest.CallForTest(t, owner), f)
	if err != nil {
		t.Fatal(err)
	}
	rows := make([]map[string]any, 0, len(page.Rows))
	for _, row := range page.Rows {
		rows = append(rows, wireObject(t, conversations.RenderPage(row, f.Now)))
	}
	return rows
}

func capturePoll(now time.Time) conversations.Filter {
	return conversations.Filter{Now: now, Limit: 1, Statuses: []string{"in_progress"}}
}

// The capture poll serves the row Python serves: encrypted transcripts are opened, listen-path
// fields are copied, a hidden newer row is skipped, and the page names its next cursor.
func TestCapturePollRow(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	codec := crypt.New("synthetic-fallback-secret-0123456789abcdef")
	s := New(b.Store, codec)
	call := apitest.CallForTest(t, ownerID)
	sealed, err := codec.Encode(ownerID, crypt.FormatEnhancedZlib, []byte(`[{"text":"Hello.","start":0,"end":1.5,"is_user":true}]`), nil)
	if err != nil {
		t.Fatal(err)
	}
	var transcript string
	if err = json.Unmarshal(sealed.Segments, &transcript); err != nil {
		t.Fatal(err)
	}
	created := time.Date(2026, 3, 1, 9, 30, 15, 123456000, time.UTC)
	seedDetail(t, b, "live", map[string]any{
		"status": "in_progress", "discarded": false, "created_at": created,
		"data_protection_level": "enhanced", "transcript_segments": transcript, "transcript_segments_compressed": true,
		"client_device_id": "device-hash", "client_platform": "ios", "private_cloud_sync_enabled": true,
		"external_data": map[string]any{"recording_origin_id": "live", "calendar_meeting_context": map[string]any{"start_time": created, "duration_minutes": int64(30)}},
	})
	seedDetail(t, b, "newer-derived", map[string]any{"status": "in_progress", "discarded": false, "v3_derived": true, "created_at": created.Add(time.Minute)})
	page, err := s.List(t.Context(), call, capturePoll(created.Add(time.Hour)))
	if err != nil || len(page.Rows) != 1 || page.Scanned != 2 || !page.More || page.NextCursor == "" {
		t.Fatalf("page %+v, %v", page, err)
	}
	wire := wireObject(t, conversations.Render(page.Rows[0]))
	external, err := json.Marshal(wire["external_data"])
	if err != nil {
		t.Fatal(err)
	}
	segments, ok := wire["transcript_segments"].([]any)
	if !ok || len(segments) != 1 || wire["data_protection_level"] != "enhanced" || wire["transcript_segments_compressed"] != true ||
		wire["client_device_id"] != "device-hash" || wire["client_platform"] != "ios" || wire["private_cloud_sync_enabled"] != true ||
		string(external) != `{"calendar_meeting_context":{"duration_minutes":30,"start_time":"2026-03-01T09:30:15.123456Z"},"recording_origin_id":"live"}` {
		t.Fatalf("wire %v", wire)
	}
}

// A server-batch capture past its transcription deadline with no speech reads as noise.
func TestCapturePollStaleEmptyCapture(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	pending := time.Date(2026, 3, 1, 9, 0, 0, 0, time.UTC)
	seedDetail(t, b, "live", map[string]any{
		"status": "in_progress", "discarded": false, "record_lane_owner": "batch_live_v1", "has_content": false,
		"structured": map[string]any{"title": ""}, "transcript_segments": []any{},
		"home_transcription_pending_at": pending, "home_transcription_deadline_at": pending.Add(2 * time.Hour),
	})
	for _, tc := range []struct {
		after time.Duration
		noise bool
	}{{time.Hour, false}, {2 * time.Hour, true}} {
		page, err := s.List(t.Context(), call, capturePoll(pending.Add(tc.after)))
		if err != nil || len(page.Rows) != 1 {
			t.Fatalf("page %+v, %v", page, err)
		}
		row := page.Rows[0]
		if tc.noise != (row.Noise && row.Status == "completed" && row.Title == "No summary") {
			t.Errorf("after %v: %+v", tc.after, row)
		}
	}
}
