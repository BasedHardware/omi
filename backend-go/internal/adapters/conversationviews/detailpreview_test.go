package conversationviews

import (
	"bytes"
	"encoding/json"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestDetailUnreadableMultipart(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	for _, id := range []string{"visible", "no-summary", "deleted", "locked", "quarantined", "discarded", "hidden"} {
		fields := map[string]any{
			"status": "completed", "deleted": id == "deleted", "data_protection_level": "standard",
			"is_locked": id == "locked", "pre_pairing_quarantined": id == "quarantined", "discarded": id == "discarded",
			"structured": map[string]any{"title": "Original", "overview": "Window garden",
				"action_items": []any{map[string]any{"description": "Buy basil"}}},
			"transcript_segments": map[string]any{
				"format": multipartFormat, "conversation_id": id,
				"parts": []any{strings.Repeat("0", 64)}, "tail": multipartBlob(t, "must not be returned"),
			},
		}
		if id == "hidden" {
			fields["sync_bridge_pending"] = map[string]any{"expires_at": listNow.Add(time.Hour).Unix()}
		}
		if id == "no-summary" {
			fields["structured"] = map[string]any{"title": "", "overview": ""}
		}
		if id == "visible" || id == "no-summary" {
			fields["user_title"] = "Herb beds"
		}
		f.capture(id, listNow.Add(-time.Hour), fields)
		res := f.detail(id, "include_discarded=false", http.Header{"X-Omi-Transcript-Preview": {"1"}})
		if id == "locked" {
			if res.Code != http.StatusPaymentRequired || strings.Contains(res.Body.String(), "Original") || strings.Contains(res.Body.String(), "Window garden") {
				t.Errorf("locked: %d %s", res.Code, res.Body)
			}
			continue
		}
		if id != "visible" && id != "no-summary" {
			if res.Code != http.StatusNotFound || strings.Contains(res.Body.String(), "Window garden") {
				t.Errorf("%s: %d %s", id, res.Code, res.Body)
			}
			continue
		}
		var failure struct {
			Detail       string                     `json:"detail"`
			Conversation map[string]json.RawMessage `json:"conversation"`
		}
		if res.Code != http.StatusServiceUnavailable || json.Unmarshal(res.Body.Bytes(), &failure) != nil || failure.Detail != "transcript_unavailable" {
			t.Errorf("missing part: %d %s", res.Code, res.Body)
			continue
		}
		if old := f.detail(id, ""); old.Code != http.StatusServiceUnavailable || old.Body.String() != `{"detail":"transcript_unavailable"}` {
			t.Errorf("without opt-in: %d %s", old.Code, old.Body)
		}
		if res.Header().Get("Cache-Control") != "no-store" {
			t.Errorf("preview can be cached")
		}
		fields["transcript_segments"] = []any{}
		f.capture(id, listNow.Add(-time.Hour), fields)
		normal := f.detail(id, "include_discarded=false")
		var full map[string]json.RawMessage
		if normal.Code != http.StatusOK || json.Unmarshal(normal.Body.Bytes(), &full) != nil {
			t.Fatalf("normal detail: %d %s", normal.Code, normal.Body)
		}
		want := map[string]json.RawMessage{"transcript_unavailable": json.RawMessage("true")}
		for _, key := range []string{"id", "created_at", "started_at", "finished_at", "source", "status", "discarded", "structured", "apps_results"} {
			want[key] = full[key]
		}
		if !maps.EqualFunc(failure.Conversation, want, func(a, b json.RawMessage) bool { return bytes.Equal(a, b) }) ||
			!bytes.Contains(full["structured"], []byte("Herb beds")) {
			t.Errorf("%s: wrong detail projection: %s", id, res.Body)
		}
	}
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/conversations/locked", nil)
	req.Header.Set("Authorization", apitest.Bearer("uid-test-other"))
	req.Header.Set("X-Omi-Transcript-Preview", "1")
	res := httptest.NewRecorder()
	f.kit.Handler().ServeHTTP(res, req)
	if res.Code != http.StatusNotFound || strings.Contains(res.Body.String(), "Window garden") {
		t.Errorf("other owner: %d %s", res.Code, res.Body)
	}
}

func TestDetailPreviewDisclosure(t *testing.T) {
	raw, err := os.ReadFile("testdata/transcript_preview.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Name    string                    `json:"name"`
		Preview bool                      `json:"preview"`
		Card    map[string]any            `json:"card"`
		Docs    map[string]map[string]any `json:"docs"`
		Markers []string                  `json:"markers"`
	}
	if err := json.Unmarshal(raw, &cases); err != nil || len(cases) == 0 {
		t.Fatalf("preview cases: %v", err)
	}
	for _, tc := range cases {
		t.Run(tc.Name, func(t *testing.T) {
			f := newListFixture(t, clock.Fixed{T: listNow}, nil)
			at := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
			for id, doc := range tc.Docs {
				f.seed("conversations/"+id, doc)
			}
			for _, id := range tc.Markers {
				f.seed("deleted_conversations/"+id, map[string]any{"id": id})
			}
			maps.Copy(tc.Card, map[string]any{
				"status": "completed", "v3_derived": true, "data_protection_level": "standard", "finished_at": at.Add(10 * time.Second),
				"structured": map[string]any{"title": "Herb beds", "overview": "Window garden",
					"action_items": []any{map[string]any{"description": "Buy basil"}}},
				"transcript_segments": map[string]any{
					"format": multipartFormat, "conversation_id": "visible",
					"parts": []any{strings.Repeat("0", 64)}, "tail": multipartBlob(t, "must not be returned"),
				},
			})
			f.capture("visible", at, tc.Card)
			res := f.detail("visible", "", http.Header{"X-Omi-Transcript-Preview": {"1"}})
			const bare = `{"detail":"transcript_unavailable"}`
			body := res.Body.String()
			if res.Code != http.StatusServiceUnavailable || !strings.Contains(body, `"detail":"transcript_unavailable"`) {
				t.Fatalf("preview: %d %s", res.Code, body)
			}
			if tc.Preview {
				if res.Header().Get("Cache-Control") != "no-store" || !strings.Contains(body, "Herb beds") ||
					!strings.Contains(body, "Window garden") || !strings.Contains(body, "Buy basil") {
					t.Errorf("missing note: %s", body)
				}
			} else if body != bare {
				t.Errorf("disclosed note: %s", body)
			}
			if old := f.detail("visible", ""); old.Code != http.StatusServiceUnavailable || old.Body.String() != bare {
				t.Errorf("without opt-in: %d %s", old.Code, old.Body)
			}
		})
	}
}
