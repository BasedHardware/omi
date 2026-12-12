package desktop

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"strconv"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/desktop/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

type fixture struct {
	ID    string `json:"id"`
	Given struct {
		Release map[string]string `json:"release"`
		Probe   string            `json:"redis_probe"`
	} `json:"given"`
	When struct {
		Method string `json:"method"`
		Path   string `json:"path"`
	} `json:"when"`
	Want struct {
		Status      int             `json:"status"`
		ContentType string          `json:"content_type"`
		JSON        json.RawMessage `json:"json"`
		Raw         *string         `json:"raw"`
	} `json:"want"`
}

type probeFunc func(context.Context, apix.Call) rules.ProbeResult

func (f probeFunc) Ping(ctx context.Context, call apix.Call) rules.ProbeResult { return f(ctx, call) }

func TestDraftParityFixtures(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("testdata/slice-1a/cases.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []fixture
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&cases); err != nil {
		t.Fatal(err)
	}
	seen, routes := map[string]bool{}, map[string]bool{}
	for _, tc := range cases {
		if tc.ID == "" || seen[tc.ID] {
			t.Fatalf("missing or duplicate case ID %q", tc.ID)
		}
		seen[tc.ID] = true
		routes[tc.When.Method+" "+tc.When.Path] = true
		t.Run(tc.ID, func(t *testing.T) {
			t.Parallel()
			tc.check(t)
		})
	}
	if len(cases) != 14 || len(routes) != 7 {
		t.Fatalf("draft corpus has %d cases and %d routes, want 14 and 7", len(cases), len(routes))
	}
}

func (tc fixture) check(t *testing.T) {
	t.Helper()
	calls := 0
	var probe RedisReadiness
	switch tc.Given.Probe {
	case "", "not_configured":
	default:
		result, ok := map[string]rules.ProbeResult{
			"ready": rules.ProbeReady, "unexpected": rules.ProbeUnexpected,
			"command": rules.ProbeCommand, "transport": rules.ProbeTransport, "auth": rules.ProbeAuth,
		}[tc.Given.Probe]
		if !ok {
			t.Fatalf("unknown Redis fixture probe %q", tc.Given.Probe)
		}
		probe = probeFunc(func(_ context.Context, call apix.Call) rules.ProbeResult {
			calls++
			if call.Tenant() != "" || call.Principal().Class != apix.AuthNone || call.Err() != nil {
				t.Errorf("probe received a non-public or expired call")
			}
			return result
		})
	}
	handler := mount(t, releaseConfig(tc.Given.Release), probe)
	got := httptest.NewRecorder()
	req := httptest.NewRequestWithContext(t.Context(), tc.When.Method, tc.When.Path, nil)
	req.Header.Set("Authorization", "Bearer invalid-firebase-token")
	handler.ServeHTTP(got, req)
	tc.checkResponse(t, got)
	wantPings := 0
	if probe != nil && tc.When.Path == "/ready" {
		wantPings = 1
	}
	if calls != wantPings {
		t.Errorf("Redis PING calls = %d, want %d", calls, wantPings)
	}
}

func releaseConfig(env map[string]string) Config {
	optional := func(name string) *string {
		if value, present := env[name]; present {
			return &value
		}
		return nil
	}
	return Config{
		ReleaseTag: optional("OMI_DESKTOP_RELEASE_TAG"), ReleaseSHA: optional("OMI_DESKTOP_RELEASE_SHA"),
		ReleaseChannel: optional("OMI_DESKTOP_RELEASE_CHANNEL"), BackendReleaseSHA: optional("OMI_DESKTOP_BACKEND_RELEASE_SHA"),
		BackendReleaseChannel: optional("OMI_DESKTOP_BACKEND_RELEASE_CHANNEL"), FallbackBackendSHA: env["OMI_BACKEND_RELEASE_SHA"],
	}
}

func (tc fixture) checkResponse(t *testing.T, got *httptest.ResponseRecorder) {
	t.Helper()
	if got.Code != tc.Want.Status || got.Header().Get("Content-Type") != tc.Want.ContentType {
		t.Fatalf("got %d %q %s, want %d %q", got.Code, got.Header().Get("Content-Type"),
			got.Body, tc.Want.Status, tc.Want.ContentType)
	}
	if tc.Want.Raw != nil {
		if got.Body.String() != *tc.Want.Raw || got.Header().Get("Content-Length") != strconv.Itoa(len(*tc.Want.Raw)) {
			t.Fatalf("got raw %q with length %q, want %q", got.Body, got.Header().Get("Content-Length"), *tc.Want.Raw)
		}
		return
	}
	actual, expected := canonicalJSON(t, got.Body.Bytes()), canonicalJSON(t, tc.Want.JSON)
	if !bytes.Equal(actual, expected) {
		t.Errorf("body = %s, want %s", actual, expected)
	}
}

func canonicalJSON(t *testing.T, raw []byte) []byte {
	t.Helper()
	var value any
	if err := json.Unmarshal(raw, &value); err != nil {
		t.Fatal(err)
	}
	encoded, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	return encoded
}

func mount(t *testing.T, cfg Config, probe RedisReadiness) http.Handler {
	t.Helper()
	unit, err := New(cfg, probe, absentEnv)
	if err != nil {
		t.Fatal(err)
	}
	kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	return kit.Handler()
}

func absentEnv(string) bool { return false }

func TestRootDoesNotCatchOtherPaths(t *testing.T) {
	t.Parallel()
	handler := mount(t, Config{}, nil)
	for _, tc := range []struct {
		method, path string
		status       int
	}{
		{"GET", "/v1/config/api-keys", 404},
		{"GET", "/v2/desktop/prompts", 404},
		{"GET", "/v1/screen-task/admission", 404},
		{"POST", "/v1/screen-task/gate", 404},
		{"POST", "/v1/proxy/gemini/models/test:generateContent", 404},
		{"POST", "/v1/proxy/gemini-stream/models/test:streamGenerateContent", 404},
		{"POST", "/v2/chat/completions", 404},
		{"POST", "/v2/realtime/session", 404},
		{"POST", "/v2/realtime/usage", 404},
		{"GET", "/health/other", 404},
		{"POST", "/", 405},
		{"HEAD", "/", 405},
		{"GET", "/v2/agent/provision", 405},
	} {
		got := httptest.NewRecorder()
		handler.ServeHTTP(got, httptest.NewRequestWithContext(t.Context(), tc.method, tc.path, nil))
		if got.Code != tc.status {
			t.Errorf("%s %s: got %d, want %d", tc.method, tc.path, got.Code, tc.status)
		}
	}
}

func TestCredentialPresenceRefusesStartup(t *testing.T) {
	t.Parallel()
	for _, key := range []string{
		"ANTHROPIC_API_KEY", "DESKTOP_ANTHROPIC_API_KEY", "OPENAI_API_KEY", "AZURE_OPENAI_API_KEY",
		"GOOGLE_APPLICATION_CREDENTIALS", "VERTEX_ACCESS_TOKEN", "GEMINI_API_KEY", "AI_STUDIO_API_KEY",
		"GOOGLE_API_KEY",
	} {
		t.Run(key, func(t *testing.T) {
			t.Parallel()
			env := map[string]string{key: ""}
			unit, err := New(Config{}, nil, func(name string) bool {
				_, set := env[name]
				return set
			})
			if err == nil || !strings.Contains(err.Error(), key) || len(unit.Routes) != 0 {
				t.Fatalf("credential presence produced %d routes and error %v", len(unit.Routes), err)
			}
		})
	}
	if _, err := New(Config{}, nil, nil); err == nil {
		t.Error("startup accepted a missing presence check")
	}
	if _, err := New(Config{}, nil, func(key string) bool {
		return key == "FIREBASE_API_KEY" || key == "GOOGLE_CALENDAR_API_KEY"
	}); err != nil {
		t.Fatalf("startup refused client-facing non-LLM configuration: %v", err)
	}
}

func TestPublicPolicyAssertion(t *testing.T) {
	t.Parallel()
	unit, err := New(Config{}, nil, absentEnv)
	if err != nil {
		t.Fatal(err)
	}
	for _, change := range []func(*apix.Policy){
		func(p *apix.Policy) { p.Auth = []apix.AuthClass{apix.AuthFirebaseUser} },
		func(p *apix.Policy) { p.Deletion = apix.GateEnforced },
		func(p *apix.Policy) { p.OptionalFirebaseAudience = true },
		func(p *apix.Policy) { p.RateLimit.Subject = apix.SubjectUID },
	} {
		route := unit.Routes[4]
		change(&route.Policy)
		if err := checkPublicRoutes([]apix.Route{route}); err == nil {
			t.Error("startup accepted a route policy capable of tenant admission")
		}
	}
}
