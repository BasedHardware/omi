package conversationviews

import (
	"context"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homemode"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Exercise both Go detail reads and the list with an actual stored source and reciprocal claim.
func TestTranscriptUnavailableDetail(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) {
		v3 := map[string]string{homemode.EnvV3: "on", homemode.EnvV3Stage: "all", homemode.EnvV3Holdout: "false"}
		c.Env = func(key string) (string, bool) { v, ok := v3[key]; return v, ok }
		c.Caches = homemode.NewCaches()
		c.Redis = func(context.Context, string) (bool, error) { return true, nil }
	})
	at := listNow.Add(-time.Hour)
	const title = "Transcript unavailable"
	const overview = "We couldn’t transcribe this recording."
	source := map[string]any{
		"recording": true, "status": "completed", "source": "omi", "has_photos": false,
		"record_lane_owner": "batch_live_v1", "record_audio_closed": true, "record_sealed_at": float64(at.Unix()),
		"v3_transcript_unavailable": true, "v3_transcript_unavailable_revision": int64(3), "record_upload_revision": int64(3),
		"claims": []any{map[string]any{"conversation_id": "card", "start": at, "end": at.Add(7 * time.Second)}},
	}
	card := map[string]any{
		"v3_derived": true, "v3_recording_ids": []any{"rec"}, "manual_end": true, "status": "completed",
		"terminal_no_derived_effects": true, "v3_transcript_unavailable": true, "v3_transcript_unavailable_revision": int64(3),
		"structured": map[string]any{"title": title, "overview": overview}, "transcript_segments": []any{},
		"source": "omi", "has_photos": false, "tile_state": "done", "kind": "conversation",
		"home_hidden": false, "home_hidden_reason": "manual_end", "sync_content_revision": int64(1),
		"data_protection_level": "standard", "recording_pieces": []any{},
	}
	f.capture("rec", at, source)
	f.capture("card", at, card)
	check := func(want int, include, exclude string) {
		t.Helper()
		for _, query := range []string{poll, ""} {
			res := f.detail("card", query)
			body := res.Body.String()
			if res.Code != want || !strings.Contains(body, include) || strings.Contains(body, exclude) {
				t.Fatalf("query %q: %d %.800s", query, res.Code, body)
			}
		}
	}
	check(http.StatusOK, overview, "No speech detected")
	list := func(want string, exclude string) {
		t.Helper()
		r := f.poll("statuses=completed&limit=10")
		if r.Code != http.StatusOK || !strings.Contains(r.Body.String(), want) || strings.Contains(r.Body.String(), exclude) {
			t.Fatalf("list: %d %.800s", r.Code, r.Body)
		}
	}
	list(title, "No speech detected")
	for _, r := range []string{
		f.detail("card", poll).Body.String(), f.detail("card", "").Body.String(),
		f.pollFrom("macos", "statuses=processing,completed&limit=10").Body.String(),
	} {
		for _, field := range []string{title, overview, `"tile_state":"done"`, `"status":"completed"`, `"home_step":"ready"`} {
			if !strings.Contains(r, field) {
				t.Fatalf("missing %q in %s", field, r)
			}
		}
	}
	for _, id := range []string{"card", "rec"} {
		t.Run("delete "+id, func(t *testing.T) {
			other := newListFixture(t, clock.Fixed{T: listNow}, nil)
			other.capture("rec", at, source)
			other.capture("card", at, card)
			other.mark(id)
			if r := other.detail("card", ""); r.Code != http.StatusNotFound {
				t.Fatalf("detail after deletion: %d", r.Code)
			}
			if r := other.poll("statuses=completed&limit=10"); r.Code != http.StatusOK || strings.Contains(r.Body.String(), title) {
				t.Fatalf("list after deletion: %d %.800s", r.Code, r.Body)
			}
		})
	}
	source["record_upload_revision"] = int64(4)
	source["has_content"] = true
	delete(source, "v3_transcript_unavailable")
	delete(source, "v3_transcript_unavailable_revision")
	f.capture("rec", at, source)
	check(http.StatusNotFound, "", title)
	list("", title)
	delete(card, "v3_transcript_unavailable")
	delete(card, "v3_transcript_unavailable_revision")
	delete(card, "terminal_no_derived_effects")
	card["structured"] = map[string]any{"title": "Later words"}
	card["transcript_segments"] = []any{map[string]any{"id": "line", "text": "Late speech", "speaker": "SPEAKER_00", "is_user": true, "start": 1.0, "end": 2.0}}
	f.capture("card", at, card)
	check(http.StatusOK, "Late speech", title)
	list("Later words", title)
	f.mark("card")
	check(http.StatusNotFound, "", "Later words")
	list("", "Later words")
}
