package integrationsstore_test

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const owner = "uid-test-integrations"
const app = "app-test-integrations"
const developerKey = "sk_slice1a-fixture"

type fixture struct {
	GateOpen     bool                      `json:"gate_open"`
	GateDown     bool                      `json:"gate_down"`
	ID           string                    `json:"id"`
	Method       string                    `json:"method"`
	Path         string                    `json:"path"`
	Auth         string                    `json:"auth"`
	Body         json.RawMessage           `json:"body"`
	Docs         map[string]map[string]any `json:"docs"`
	Enabled      bool                      `json:"enabled"`
	Capabilities []string                  `json:"capabilities"`
	NoApp        bool                      `json:"no_app"`
	Status       int                       `json:"status"`
	Response     json.RawMessage           `json:"response"`
	ContentType  string                    `json:"content_type"`
	Reads        int64                     `json:"reads"`
}

func TestSlice1aSurface(t *testing.T) {
	t.Parallel()
	want := []string{
		"GET /v1/calendar/meetings",
		"GET /v1/calendar/meetings/{meeting_id}",
		"GET /v1/calendar/onboarding/status",
		"GET /v1/import/jobs",
		"GET /v1/import/jobs/{job_id}",
		"GET /v1/integrations/{app_key}",
		"GET /v1/messaging/links",
		"GET /v1/x/connection-status",
		"GET /v1/x/posts",
		"GET /v2/integrations/{app_id}/conversations",
		"GET /v2/integrations/{app_id}/memories",
		"GET /v2/integrations/{app_id}/tasks",
		"POST /v2/integrations/{app_id}/search/conversations",
	}
	routes := integrationsstore.Unit(nil, nil, integrationsstore.ChannelConfig{}, integrationsstore.Views{}).Routes
	got := make([]string, 0, len(routes))
	for _, route := range routes {
		got = append(got, route.Method+" "+route.Pattern)
	}
	slices.Sort(got)
	if !slices.Equal(got, want) {
		t.Fatalf("Slice 1a routes = %v, want %v", got, want)
	}
}

func TestSlice1aHTTPParity(t *testing.T) {
	raw, err := os.ReadFile("../../../testdata/parity/integrations/slice1a.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []fixture
	if err := json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	for _, c := range cases {
		t.Run(c.ID, func(t *testing.T) {
			runCase(t, c)
		})
	}
}

func runCase(t *testing.T, c fixture) {
	t.Helper()
	bench := docstoretest.Open(t)
	client := redistest.Open(t, os.Getenv)
	c.seed(t, bench, client)
	project := strings.Split(bench.Raw.Doc("probe/probe").Path, "/")[1]
	host := os.Getenv(docstoretest.HostEnv)
	// The SDK's implicit emulator dial bypasses the accounting interceptors.
	t.Setenv(docstoretest.HostEnv, "")
	var reads, writes atomic.Int64
	docs, err := docstore.Open(t.Context(), docstore.Config{
		Project: project, Emulator: host,
	}, docstore.Accounting{
		Enabled: func(_ context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
		Write:   func(_, _, _ string) { writes.Add(1) },
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := docs.Close(); err != nil {
			t.Error(err)
		}
	})
	handler := fixtureHandler(t, docs, client, c)
	req := httptest.NewRequestWithContext(t.Context(), c.Method, c.Path, strings.NewReader(string(c.Body)))
	switch c.Auth {
	case "user":
		req.Header.Set("Authorization", apitest.Bearer(owner))
	case "app":
		req.Header.Set("Authorization", "Bearer "+developerKey)
	case "bad-app":
		req.Header.Set("Authorization", "Bearer sk_invalid-fixture")
	}
	req.Header.Set("Content-Type", "application/json")
	w := httptest.NewRecorder()
	handler.ServeHTTP(w, req)
	if w.Code != c.Status {
		t.Errorf("status = %d, want %d (%s)", w.Code, c.Status, w.Body)
	}
	if c.ContentType == "" {
		assertJSON(t, w.Body.Bytes(), c.Response)
	} else {
		if got := w.Header().Get("Content-Type"); got != c.ContentType {
			t.Errorf("Content-Type = %q, want %q", got, c.ContentType)
		}
		actual, err := json.Marshal(w.Body.String())
		if err != nil {
			t.Fatal(err)
		}
		assertJSON(t, actual, c.Response)
	}
	if got := reads.Load(); got != c.Reads {
		t.Errorf("Firestore reads = %d, want %d", got, c.Reads)
	}
	if got := writes.Load(); got != 0 {
		t.Errorf("Firestore writes = %d, want zero", got)
	}
}

func (c fixture) seed(t *testing.T, bench docstoretest.Bench, client *redisx.Client) {
	t.Helper()
	if c.Auth == "app" && !c.NoApp {
		actions := make([]map[string]string, 0, len(c.Capabilities))
		for _, capability := range c.Capabilities {
			actions = append(actions, map[string]string{"action": capability})
		}
		seedDoc(t, bench, "plugins_data/"+app, map[string]any{"external_integration": map[string]any{"actions": actions}})
	}
	if c.Auth == "app" {
		hash := sha256.Sum256([]byte(strings.TrimPrefix(developerKey, "sk_")))
		seedDoc(t, bench, "plugins_data/"+app+"/api_keys/key", map[string]any{"hashed": hex.EncodeToString(hash[:])})
	}
	for path, fields := range c.Docs {
		seedDoc(t, bench, path, castFixtureFields(t, fields))
	}
	key := "users:" + owner + ":enabled_plugins"
	if c.Enabled {
		if _, err := client.Do(t.Context(), "SADD", key, app); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() {
			if _, err := client.Do(context.WithoutCancel(t.Context()), "DEL", key); err != nil {
				t.Error(err)
			}
		})
	}
}

func fixtureHandler(t *testing.T, docs *docstore.Store, client *redisx.Client, c fixture) http.Handler {
	t.Helper()
	store, err := integrationsstore.New(docs, client)
	if err != nil {
		t.Fatal(err)
	}
	var deletionGate apix.Gate = markerGate{docs: docs}
	if c.GateDown {
		deletionGate = unavailableGate{}
	} else if c.GateOpen {
		deletionGate = apitest.OpenGate{}
	}
	owners := fixtureViews{}
	policies := fixtureChannels(c.ID)
	unit := integrationsstore.Unit(store, owners, policies, integrationsstore.Views{Memories: owners, Conversations: owners, Tasks: owners})
	auth := make(apix.Authenticators)
	auth[apix.AuthDevAPIKey] = store
	return apitest.Open(t, unit, apitest.Deps{
		Gate: deletionGate, Limiter: apitest.Unlimited{}, Auth: auth,
	}).Handler()
}

func seedDoc(t *testing.T, bench docstoretest.Bench, path string, fields map[string]any) {
	t.Helper()
	if _, err := bench.Raw.Doc(path).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func castFixtureFields(t *testing.T, fields map[string]any) map[string]any {
	t.Helper()
	for key, v := range fields {
		if value, ok := v.(string); ok && strings.HasPrefix(value, "timestamp:") {
			stamp, err := time.Parse(time.RFC3339Nano, strings.TrimPrefix(value, "timestamp:"))
			if err != nil {
				t.Fatal(err)
			}
			fields[key] = stamp
		}
	}
	return fields
}

func assertJSON(t *testing.T, got, want []byte) {
	t.Helper()
	actual, expected := canonicalJSON(t, got), canonicalJSON(t, want)
	if actual != expected {
		t.Errorf("response = %s, want %s", actual, expected)
	}
}

func canonicalJSON(t *testing.T, raw []byte) string {
	t.Helper()
	var value any
	if err := json.Unmarshal(raw, &value); err != nil {
		t.Fatalf("invalid JSON response %q: %v", raw, err)
	}
	normalized, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	return string(normalized)
}

type unavailableGate struct{}

func (unavailableGate) Status(context.Context, string) (apix.Marker, error) {
	return apix.Marker{}, errors.New("fixture: deletion authority unavailable")
}

type markerGate struct{ docs *docstore.Store }

func (g markerGate) Status(ctx context.Context, owner string) (apix.Marker, error) {
	fields, err := g.docs.ReadDeletionMarker(ctx, owner)
	return apix.Marker{Exists: fields != nil, Status: fields["wipe_status"]}, err
}
