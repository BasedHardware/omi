package conversationviews

import (
	"encoding/json"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func committedFixture() map[string]any {
	start := time.Date(2026, 12, 1, 10, 0, 0, 0, time.UTC)
	return map[string]any{
		"id": "note", "created_at": start, "started_at": start, "finished_at": start.Add(4 * time.Second),
		"status": "completed", "language": "en", "structured": map[string]any{
			"title": "Discussion 2", "category": "work", "emoji": "📓",
		},
	}
}

func TestRenderCommittedTitleAndStarred(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, title, userTitle string
		starred, hold          bool
	}{
		{name: "R1", title: "Edited title", userTitle: "Edited title"},
		{name: "R2", title: "", starred: true, hold: true},
		{name: "R2 keeps user title", title: "My title", userTitle: "My title", starred: true, hold: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			fields := committedFixture()
			fields["user_title"], fields["starred"] = tc.userTitle, tc.starred
			version := time.Date(2026, 12, 1, 11, 0, 0, 0, time.UTC)
			body, err := RenderCommitted(fields, RenderOptions{Version: version, ApplyHold: tc.hold})
			if err != nil {
				t.Fatal(err)
			}
			wire := wireObject(t, body)
			note, ok := wire["structured"].(map[string]any)
			if !ok || note["title"] != tc.title || note["category"] != "work" || note["emoji"] != "📓" {
				t.Fatalf("structured = %#v", wire["structured"])
			}
			if wire["starred"] != tc.starred || wire["updated_at"] != "2026-12-01T11:00:00Z" ||
				wire["recorded_start"] != "2026-12-01T10:00:00Z" || wire["language"] != "en" {
				t.Fatalf("wire = %#v", wire)
			}
		})
	}
}

func TestRenderCommittedAttachments(t *testing.T) {
	t.Parallel()
	fields := committedFixture()
	fields["has_photos"] = true
	fields["transcript_segments"] = map[string]any{"format": multipartFormat}
	opts := RenderOptions{
		Segments: []any{map[string]any{"text": "synthetic", "start": 1, "end": 2, "is_user": true}},
		Photos: []map[string]any{{
			"base64": "", "storage_id": "frame", "created_at": time.Date(2026, 12, 1, 10, 0, 0, 0, time.UTC),
			"content_type": " IMAGE/PNG ", "private_receipt": "excluded",
		}},
		AppResults: []any{map[string]any{"app_id": "app", "content": "result", "private_receipt": "excluded"}},
	}
	body, err := RenderCommitted(fields, opts)
	if err != nil {
		t.Fatal(err)
	}
	wire := wireObject(t, body)
	for _, tc := range []struct{ collection, key, value string }{
		{"transcript_segments", "text", "synthetic"}, {"photos", "content_type", "image/png"}, {"apps_results", "content", "result"},
	} {
		items, ok := wire[tc.collection].([]any)
		if !ok || len(items) != 1 {
			t.Fatalf("%s = %#v", tc.collection, wire[tc.collection])
		}
		item, ok := items[0].(map[string]any)
		if !ok || item[tc.key] != tc.value || item["private_receipt"] != nil {
			t.Errorf("%s = %#v", tc.collection, items)
		}
	}
	if wire["updated_at"] != nil || wire["recorded_end"] != "2026-12-01T10:00:02Z" {
		t.Fatalf("wire timestamps = %v, %v", wire["updated_at"], wire["recorded_end"])
	}
	if _, ok := fields["transcript_segments"].(map[string]any); !ok {
		t.Fatal("render changed the committed input")
	}
}

func TestRenderCommittedRefusesUnopenedRows(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		field string
		value any
		want  error
	}{
		{"recording", true, ErrMissing},
		{"deleted", true, ErrMissing},
		{"is_locked", true, ErrLocked},
		{"has_photos", true, ErrUnsupported},
		{"data_protection_level", "enhanced", crypt.ErrUnreadable},
		{"home_transcription_deadline_at", time.Date(2026, 12, 1, 10, 0, 0, 0, time.UTC), ErrUnsupported},
	} {
		t.Run(tc.field, func(t *testing.T) {
			t.Parallel()
			fields := committedFixture()
			fields[tc.field] = tc.value
			body, err := RenderCommitted(fields, RenderOptions{ApplyHold: true})
			if !errors.Is(err, tc.want) || body != nil {
				t.Fatalf("render = %#v, %v, want %v", body, err, tc.want)
			}
		})
	}
}

func wireObject(t *testing.T, body map[string]any) map[string]any {
	t.Helper()
	raw, err := json.Marshal(body)
	if err != nil {
		t.Fatal(err)
	}
	var wire map[string]any
	if err := json.Unmarshal(raw, &wire); err != nil {
		t.Fatal(err)
	}
	return wire
}

func TestActionItemsKeepHoldTitle(t *testing.T) {
	t.Parallel()
	fields := committedFixture()
	fields["structured"] = map[string]any{"title": "Discussion 2", "action_items": []any{map[string]any{"description": "Follow up"}}}
	body, err := RenderCommitted(fields, RenderOptions{ApplyHold: true})
	if err != nil {
		t.Fatal(err)
	}
	note, ok := body["structured"].(map[string]any)
	if !ok || note["title"] != "Discussion 2" {
		t.Errorf("note %+v", note)
	}
}
