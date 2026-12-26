package apidreplay

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore/oauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

type localProvider struct{ target *url.URL }

func (l localProvider) RoundTrip(r *http.Request) (*http.Response, error) {
	req := r.Clone(r.Context())
	req.URL.Host, req.URL.Scheme = l.target.Host, l.target.Scheme
	return http.DefaultTransport.RoundTrip(req)
}

func directoryReplay(t *testing.T, raw []byte, e env, recorded parityCase) apix.Unit {
	t.Helper()
	var c updatesCase
	if err := json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	var count atomic.Int32
	callback := strings.HasPrefix(recorded.ID, "task-callback-")
	create := strings.HasPrefix(recorded.ID, "task-provider-")
	asana := strings.HasPrefix(recorded.ID, "task-asana-")
	var refreshed atomic.Bool
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		i := int(count.Add(1)) - 1
		var expected struct {
			Method string `json:"method"`
			Body   string `json:"body_sha256"`
			Path   string `json:"path"`
		}
		if i >= len(c.Then.Effects) || json.Unmarshal(c.Then.Effects[i], &expected) != nil || expected.Method != r.Method || expected.Path != r.URL.Path {
			t.Errorf("unexpected provider request %d: %s %s", i, r.Method, r.URL.Path)
			w.WriteHeader(599)
			return
		}
		body, err := io.ReadAll(r.Body)
		if err != nil || fmt.Sprintf("%x", sha256.Sum256(body)) != expected.Body {
			t.Error("provider request body differs")
		}
		auth := "local-test-value"
		if callback || asana || (create && !strings.Contains(recorded.ID, "clickup")) {
			auth = "Bearer local-test-value"
			if refreshed.Load() {
				auth = "Bearer renewed"
			}
			if callback && r.Method == http.MethodPost || r.URL.Path == "/-/oauth_token" || r.URL.Path == "/token" {
				auth = ""
				refreshed.Store(true)
			}
		}
		if r.Header.Get("Authorization") != auth {
			t.Error("incorrect provider authorization")
		}
		for _, row := range c.Given.Providers {
			query := url.Values{}
			for k, v := range row.Match.Query {
				query.Set(k, v)
			}
			if row.Match.Path == r.URL.Path && query.Encode() == r.URL.Query().Encode() {
				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(row.Respond.Status)
				if _, err := w.Write(row.Respond.JSON); err != nil {
					t.Error(err)
				}
				return
			}
		}
		t.Error("no matching provider stub")
		w.WriteHeader(599)
	}))
	t.Cleanup(func() {
		server.Close()
		if int(count.Load()) != len(c.Then.Effects) {
			t.Errorf("provider requests: got %d want %d", count.Load(), len(c.Then.Effects))
		}
	})
	if asana || create || callback {
		target, err := url.Parse(server.URL)
		if err != nil {
			t.Fatal(err)
		}
		provider := taskintegrationsstore.Providers{Store: taskintegrationsstore.New(e.Docs, nil, nil, nil), Client: &http.Client{Transport: localProvider{target}}, Clock: e.Clock, ClientID: recorded.Given.Variables["ASANA_CLIENT_ID"], ClientSecret: recorded.Given.Variables["ASANA_CLIENT_SECRET"], GoogleID: recorded.Given.Variables["GOOGLE_TASKS_CLIENT_ID"], GoogleSecret: recorded.Given.Variables["GOOGLE_TASKS_CLIENT_SECRET"]}
		if callback {
			env := recorded.Given.Variables
			return taskintegrations.CallbackUnit(oauth.Callbacks{Docs: e.Docs, Client: provider.Client, Clock: provider.Clock, ClientID: provider.ClientID, ClientSecret: provider.ClientSecret, GoogleID: provider.GoogleID, GoogleSecret: provider.GoogleSecret, Redis: e.Redis, BaseURL: env["BASE_API_URL"], TodoistID: env["TODOIST_CLIENT_ID"], TodoistSecret: env["TODOIST_CLIENT_SECRET"], ClickUpID: env["CLICKUP_CLIENT_ID"], ClickUpSecret: env["CLICKUP_CLIENT_SECRET"]})
		}
		if create {
			return taskintegrations.ProviderUnit(provider)
		}
		return taskintegrations.AsanaUnit(provider)
	}
	client, err := httpx.New(server.URL, 0, 10*time.Second, e.Clock)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(client.Close)
	return taskintegrations.ClickUpUnit(taskintegrationsstore.ClickUp{Store: taskintegrationsstore.New(e.Docs, nil, nil, nil), Client: client})
}
func TestTaskClickUp(t *testing.T)  { replayStages(t, "task-clickup") }
func TestTaskAsana(t *testing.T)    { replayStages(t, "task-asana") }
func TestTaskProvider(t *testing.T) { replayStages(t, "task-provider") }
func TestTaskCallback(t *testing.T) { replayStages(t, "task-callback") }
