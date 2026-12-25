package usercontent_test

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io/fs"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

const (
	recapDelete   = "/v1/users/daily-summaries/recap"
	profileDelete = "/v1/users/ai-profile"
	webhookPath   = "/v1/users/developer/webhook/audio_bytes"
	buttonPath    = "/v1/users/developer/button-event"
	statusPath    = "/v1/users/developer/webhooks/status"
	gesture       = `{"button_event":"single_tap","device_id":"device","event_id":"248396FC2C80413BA6F8ED4693CC1295","timestamp":"2026-01-02T03:04:05.1234+05:30"}`
)

type stagedPorts struct {
	owner, setting, recap string
	kind                  usercontent.WebhookType
	event                 usercontent.ButtonEvent
	toggle                bool
	err                   error
}

func (s *stagedPorts) DeleteRecap(_ context.Context, c apix.Call, id string) error {
	s.owner, s.recap = c.Tenant(), id
	return s.err
}

func (s *stagedPorts) DeleteProfile(_ context.Context, c apix.Call) error {
	s.owner = c.Tenant()
	return s.err
}

func (s *stagedPorts) ConfigureWebhook(_ context.Context, c apix.Call, kind usercontent.WebhookType, url string) error {
	s.owner, s.kind, s.setting = c.Tenant(), kind, url
	return s.err
}

func (s *stagedPorts) WebhookURL(_ context.Context, c apix.Call, kind usercontent.WebhookType) (string, error) {
	s.owner, s.kind = c.Tenant(), kind
	return s.setting, s.err
}

func (s *stagedPorts) ToggleWebhook(_ context.Context, c apix.Call, kind usercontent.WebhookType, enabled bool) error {
	s.owner, s.kind, s.toggle = c.Tenant(), kind, enabled
	return s.err
}

func (s *stagedPorts) WebhookStatus(_ context.Context, c apix.Call) (map[usercontent.WebhookType]bool, error) {
	s.owner = c.Tenant()
	states := make(map[usercontent.WebhookType]bool, 5)
	states[usercontent.AudioBytes] = true
	states[usercontent.RealtimeTranscript] = false
	states[usercontent.MemoryCreated] = true
	states[usercontent.DaySummary] = true
	states[usercontent.ButtonEventWebhook] = false
	return states, s.err
}

func (s *stagedPorts) ButtonEvent(_ context.Context, c apix.Call, event usercontent.ButtonEvent) error {
	s.owner, s.event = c.Tenant(), event
	return s.err
}

type closedGate struct{}

func (closedGate) Status(context.Context, string) (apix.Marker, error) {
	return apix.Marker{Exists: true, Status: "in_progress"}, nil
}

func mountSliceB(t *testing.T, ports *stagedPorts, gate apix.Gate) *apitest.Kit {
	t.Helper()
	kit, err := apitest.Mount(usercontent.SliceBUnit(ports, ports), apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: gate, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	return kit
}

func sliceBRequest(t *testing.T, kit *apitest.Kit, method, path, body, auth string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, path, strings.NewReader(body))
	req.Header.Set("Content-Type", "application/json")
	if auth != "" {
		req.Header.Set("Authorization", auth)
	}
	got := httptest.NewRecorder()
	kit.Handler().ServeHTTP(got, req)
	return got
}

func TestSliceBHTTP(t *testing.T) {
	t.Parallel()
	const ok = `{"message":null,"status":"ok"}`
	const setting = "https://example.test/events,5"
	cases := []struct {
		name, method, path, body string
		code                     int
		want                     string
	}{
		{"recap delete", "DELETE", recapDelete, "", 200, ok},
		{"profile delete", "DELETE", profileDelete, "", 204, ""},
		{"set webhook", "POST", webhookPath, `{"url":"` + setting + `"}`, 200, ok},
		{"get webhook", "GET", webhookPath, "", 200, `{"url":"` + setting + `"}`},
		{"disable webhook", "POST", webhookPath + "/disable", "", 200, ok},
		{"enable webhook", "POST", webhookPath + "/enable", "", 200, ok},
		{"button event", "POST", buttonPath, gesture, 200, ok},
		{"webhook statuses", "GET", statusPath, "", 200, `{"audio_bytes":true,"button_event":false,"day_summary":true,"memory_created":true,"realtime_transcript":false}`},
	}
	if unit := usercontent.SliceBUnit(nil, nil); len(unit.Routes) != len(cases) {
		t.Fatalf("got %d routes, want %d", len(unit.Routes), len(cases))
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			ports := &stagedPorts{setting: setting}
			kit := mountSliceB(t, ports, apitest.OpenGate{})
			for _, auth := range []string{"", "Bearer invalid"} {
				got := sliceBRequest(t, kit, tc.method, tc.path, tc.body, auth)
				if got.Code != 401 || ports.owner != "" {
					t.Fatalf("unauthorized request touched the port or got %d: %s", got.Code, got.Body)
				}
			}
			blocked := sliceBRequest(t, mountSliceB(t, ports, closedGate{}), tc.method, tc.path, tc.body, apitest.Bearer("fixture-owner"))
			if blocked.Code != 403 || ports.owner != "" || !strings.Contains(blocked.Body.String(), "account_deletion_in_progress") {
				t.Fatalf("deletion gate touched the port or returned %d: %s", blocked.Code, blocked.Body)
			}
			got := sliceBRequest(t, kit, tc.method, tc.path, tc.body, apitest.Bearer("fixture-owner"))
			if got.Code != tc.code || strings.TrimSpace(got.Body.String()) != tc.want || ports.owner != "fixture-owner" {
				t.Fatalf("got %d %s for owner %q", got.Code, got.Body, ports.owner)
			}
			switch tc.name {
			case "recap delete":
				if ports.recap != "recap" {
					t.Errorf("recap port received %q", ports.recap)
				}
			case "set webhook", "get webhook", "enable webhook", "disable webhook":
				if ports.kind != usercontent.AudioBytes || ports.toggle != (tc.name == "enable webhook") {
					t.Errorf("webhook port received %q and %v", ports.kind, ports.toggle)
				}
			case "button event":
				want := usercontent.ButtonEvent{Gesture: "single_tap", DeviceID: "device", EventID: "248396fc-2c80-413b-a6f8-ed4693cc1295", Timestamp: "2026-01-02T03:04:05.123400+05:30"}
				if ports.event != want {
					t.Errorf("button port received %+v", ports.event)
				}
			}
		})
	}
}

func TestSliceBRefusals(t *testing.T) {
	t.Parallel()
	tests := []struct {
		name, method, path, body string
		portErr                  error
		code                     int
		want, retry              string
	}{
		{"recap missing", "DELETE", recapDelete, "", usercontent.ErrMissing, 404, `{"detail":"Daily summary not found"}`, ""},
		{"profile missing", "DELETE", profileDelete, "", usercontent.ErrMissing, 404, `{"detail":"User not found"}`, ""},
		{"recap busy", "DELETE", recapDelete, "", usercontent.ErrAccountGateBusy, 409, `{"detail":"account_gate_busy"}`, "2"},
		{"profile busy", "DELETE", profileDelete, "", usercontent.ErrAccountGateBusy, 409, `{"detail":"account_gate_busy"}`, "2"},
		{"unsafe URL", "POST", webhookPath, `{"url":"https://example.test"}`, usercontent.ErrUnsafeWebhookURL, 400, `{"detail":"Webhook URL must be a valid public http(s) address"}`, ""},
		{"adapter unavailable", "GET", statusPath, "", usercontent.ErrUnavailable, 503, `{"detail":"User content unavailable"}`, ""},
		{"adapter error", "GET", statusPath, "", errors.New("private diagnostics"), 500, "Internal Server Error", ""},
		{"unknown type on set", "POST", strings.Replace(webhookPath, "audio_bytes", "bad", 1), `{"url":""}`, nil, 422, `"type":"enum"`, ""},
		{"unknown type on get", "GET", strings.Replace(webhookPath, "audio_bytes", "bad", 1), "", nil, 422, `"ctx":{"expected":"'audio_bytes',`, ""},
		{"unknown type on enable", "POST", strings.Replace(webhookPath, "audio_bytes", "bad", 1) + "/enable", "", nil, 422, `"type":"enum"`, ""},
		{"unknown type on disable", "POST", strings.Replace(webhookPath, "audio_bytes", "bad", 1) + "/disable", "", nil, 422, `"type":"enum"`, ""},
		{"no body", "POST", webhookPath, "", nil, 422, `"type":"missing"`, ""},
		{"wrong body shape", "POST", webhookPath, `[]`, nil, 422, `"type":"model_attributes_type"`, ""},
		{"malformed JSON", "POST", webhookPath, `{"url":}`, nil, 422, `"type":"json_invalid"`, ""},
		{"missing URL", "POST", webhookPath, `{}`, nil, 422, `"loc":["body","url"]`, ""},
		{"null URL", "POST", webhookPath, `{"url":null}`, nil, 422, `"type":"string_type"`, ""},
		{"nonstr URL", "POST", webhookPath, `{"url":1}`, nil, 422, `"type":"string_type"`, ""},
		{"missing device", "POST", buttonPath, `{}`, nil, 422, `"loc":["body","device_id"]`, ""},
		{"bad gesture", "POST", buttonPath, strings.Replace(gesture, "single_tap", "tap", 1), nil, 422, `"type":"literal_error"`, ""},
		{"short device", "POST", buttonPath, strings.Replace(gesture, `"device"`, `""`, 1), nil, 422, `"type":"string_too_short"`, ""},
		{"long device", "POST", buttonPath, strings.Replace(gesture, "device\"", strings.Repeat("é", 129)+"\"", 1), nil, 422, `"type":"string_too_long"`, ""},
		{"long session", "POST", buttonPath, gesture[:len(gesture)-1] + `,"session_id":"` + strings.Repeat("é", 129) + `"}`, nil, 422, `"type":"string_too_long"`, ""},
		{"short session", "POST", buttonPath, gesture[:len(gesture)-1] + `,"session_id":""}`, nil, 422, `"type":"string_too_short"`, ""},
		{"invalid UUID", "POST", buttonPath, strings.Replace(gesture, "248396FC2C80413BA6F8ED4693CC1295", "garbage", 1), nil, 422, `"type":"uuid_parsing"`, ""},
		{"naive timestamp", "POST", buttonPath, strings.Replace(gesture, "+05:30", "", 1), nil, 422, `"type":"timezone_aware"`, ""},
		{"invalid timestamp", "POST", buttonPath, strings.Replace(gesture, "2026-01-02T03:04:05.1234+05:30", "garbage", 1), nil, 422, `"type":"datetime_from_date_parsing"`, ""},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			ports := &stagedPorts{err: tc.portErr}
			got := sliceBRequest(t, mountSliceB(t, ports, apitest.OpenGate{}), tc.method, tc.path, tc.body, apitest.Bearer("fixture-owner"))
			if got.Code != tc.code || !strings.Contains(got.Body.String(), tc.want) || got.Header().Get("Retry-After") != tc.retry ||
				strings.Contains(got.Body.String(), "private diagnostics") {
				t.Fatalf("got %d %s Retry-After=%q", got.Code, got.Body, got.Header().Get("Retry-After"))
			}
			if tc.code == 422 && ports.owner != "" {
				t.Fatal("validation dispatched a call")
			}
		})
	}
}

func TestSliceBDraftFixturesParse(t *testing.T) {
	t.Parallel()
	files := os.DirFS("testdata/slice-b")
	names, err := fs.Glob(files, "*.json")
	if err != nil || len(names) != 40 {
		t.Fatalf("got %d draft cases: %v", len(names), err)
	}
	for _, name := range names {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			data, err := fs.ReadFile(files, name)
			if err != nil {
				t.Fatal(err)
			}
			var fixture struct {
				ID        string   `json:"id"`
				Schema    string   `json:"schema"`
				Unit      string   `json:"unit"`
				Rules     []string `json:"rules"`
				Normalize []string `json:"normalize"`
				Given     struct {
					Clock     time.Time                  `json:"clock"`
					IDSeed    int64                      `json:"id_seed"`
					Firestore map[string]json.RawMessage `json:"firestore"`
					Providers []json.RawMessage          `json:"providers"`
					Redis     map[string]string          `json:"redis"`
					Observe   []string                   `json:"redis_observe"`
					Hashes    []string                   `json:"redis_hash_observe"`
				} `json:"given"`
				When struct {
					Method  string          `json:"method"`
					Path    string          `json:"path"`
					Headers [][2]string     `json:"headers"`
					Query   [][2]string     `json:"query"`
					JSON    json.RawMessage `json:"json"`
				} `json:"when"`
				Then json.RawMessage `json:"then"`
			}
			if !json.Valid(data) {
				t.Fatal("malformed draft fixture")
			}
			decoder := json.NewDecoder(bytes.NewReader(data))
			decoder.DisallowUnknownFields()
			if err := decoder.Decode(&fixture); err != nil {
				t.Fatal(err)
			}
			if fixture.ID+".json" != name || fixture.Schema != "parity-case/v1" || fixture.Unit != "user-content" ||
				len(fixture.Rules) == 0 || fixture.Given.Clock.IsZero() || fixture.Given.IDSeed == 0 ||
				fixture.When.Method == "" || !strings.HasPrefix(fixture.When.Path, "/v1/") || string(fixture.Then) != "null" {
				t.Fatalf("invalid Slice B draft envelope: %s", name)
			}
		})
	}
}
