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

	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	integrationapi "github.com/BasedHardware/omi/backend-go/internal/api/integrations"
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

func TestMessagingSharedReads(t *testing.T) {
	// Two deletion checks, one links query, one switch and one plan.
	runCase(t, fixture{ID: "messaging_shared_reads", Method: "GET", Path: "/v1/messaging/links", Auth: "user",
		Docs: map[string]map[string]any{
			"config/messaging": {"telegram": true, "imessage": true, "whatsapp": false},
			"users/" + owner:   {"paid": true},
		}, Status: 200, Reads: 5, Response: json.RawMessage(`{"links":[],"availability":{
 "telegram":{"available":true,"reason":null,"waitlisted":false},
 "imessage":{"available":true,"reason":null,"waitlisted":false},
 "whatsapp":{"available":false,"reason":"channel_disabled","waitlisted":false}
 }}`)})
}

func TestSearchSpeakerType(t *testing.T) {
	runCase(t, fixture{ID: "search_invalid_speaker", Method: "POST", Path: "/v2/integrations/" + app + "/search/conversations?uid=" + owner, Auth: "app",
		Body: json.RawMessage(`{"speaker_id":42}`), Status: 422, Reads: 2, Response: json.RawMessage(`{"detail":[{"loc":["body","speaker_id"],"type":"string_type","msg":"Input should be a valid string","input":42}]}`)})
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
	client := redistest.Open(t, os.Getenv)
	bench := docstoretest.Open(t)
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
	owners := fixtureViews{readPlan: c.ID == "messaging_shared_reads"}
	policies := fixtureChannels(c.ID)
	unit := integrationapi.Unit(integrationsstore.Bind(store, owners, policies, integrationsstore.Views{Memories: owners, Conversations: owners, Tasks: owners}))
	auth := make(apix.Authenticators)
	auth[apix.AuthDevAPIKey] = store
	return apitest.Open(t, unit, apitest.Deps{ActivityHook: apitest.IgnoreActivity,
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

func TestPendingCancellationOnImportReads(t *testing.T) {
	const job = `{"job_id":"job","status":"cancelled","cancellation_pending":true,"source_type":null,
 "total_files":null,"processed_files":null,"conversations_created":null,"conversations_skipped":null,
 "created_at":"2026-12-01","error":null}`
	for path, response := range map[string]string{"/v1/import/jobs": "[" + job + "]", "/v1/import/jobs/job": job} {
		t.Run(path, func(t *testing.T) {
			runCase(t, fixture{Method: "GET", Path: path, Auth: "user", Docs: map[string]map[string]any{
				"import_jobs/job": {"uid": owner, "id": "job", "status": "cancelled", "created_at": "2026-12-01", "cancellation_pending": true},
			}, Status: 200, Reads: 3, Response: json.RawMessage(response)})
		})
	}
}
