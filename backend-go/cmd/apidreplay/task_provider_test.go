package apidreplay

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore/oauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

type taskTransport struct{ target *url.URL }

// Only the provider uses this clock. It checks the token expiry after the
// fenced connection read and before sending the create request.
type taskExpiryClock struct {
	clock.Fixed
	markDeleted func()
}

func (c taskExpiryClock) Now() time.Time {
	c.markDeleted()
	return c.T
}

func taskDeletionAtExpiry(t *testing.T, fixed clock.Fixed, mark func()) (clock.Clock, func(int)) {
	t.Helper()
	var deleted atomic.Bool
	beforePost := sync.OnceFunc(func() {
		mark()
		deleted.Store(true)
	})
	return taskExpiryClock{fixed, beforePost}, func(int) {
		if !deleted.Load() {
			t.Error("provider called before the deletion marker was committed")
		}
	}
}

func (l taskTransport) RoundTrip(r *http.Request) (*http.Response, error) {
	req := r.Clone(r.Context())
	req.URL.Host, req.URL.Scheme = l.target.Host, l.target.Scheme
	req.Header.Set("X-Parity-Origin", r.URL.Host)
	return http.DefaultTransport.RoundTrip(req)
}

type providerCall struct {
	Origin  string `json:"origin"`
	Method  string `json:"method"`
	Path    string `json:"path"`
	Query   string `json:"query"`
	Content string `json:"content"`
	Body    string `json:"body_sha256"`
	Auth    string `json:"auth_sha256"`
}

// For disconnect cases use a real loopback client. Block the provider
// response or the first fenced transaction read until net/http observes
// the closed connection. Capture the handler output even after it closes.
func taskDisconnect(t *testing.T, phase string, costs []docstore.Accounting) (func(int), func(http.Handler, *httptest.ResponseRecorder, *http.Request)) {
	t.Helper()
	if phase == "" {
		return nil, func(h http.Handler, w *httptest.ResponseRecorder, r *http.Request) { h.ServeHTTP(w, r) }
	}
	ctx, cancel := context.WithCancel(t.Context())
	t.Cleanup(cancel)
	gone := make(chan struct{})
	disconnect := sync.OnceFunc(func() {
		cancel()
		select {
		case <-gone:
		case <-time.After(5 * time.Second):
			t.Error("server never observed disconnect")
		}
	})
	serve := func(h http.Handler, w *httptest.ResponseRecorder, req *http.Request) {
		server := httptest.NewServer(http.HandlerFunc(func(_ http.ResponseWriter, r *http.Request) {
			context.AfterFunc(r.Context(), func() { close(gone) })
			h.ServeHTTP(w, r)
		}))
		defer server.Close()
		clientReq, err := http.NewRequestWithContext(ctx, req.Method, server.URL+req.RequestURI, req.Body)
		if err != nil {
			t.Fatal(err)
		}
		clientReq.Header = req.Header
		resp, err := server.Client().Do(clientReq)
		if err == nil {
			if closeErr := resp.Body.Close(); closeErr != nil {
				t.Error(closeErr)
			}
		}
		if !errors.Is(err, context.Canceled) {
			t.Errorf("expected client disconnect, got %v", err)
		}
	}
	if phase == "store" {
		var exchanged atomic.Bool
		read := costs[0].Read
		costs[0].Read = func(collection, kind, caller string, n int) {
			read(collection, kind, caller, n)
			if exchanged.Load() {
				disconnect()
			}
		}
		return func(int) { exchanged.Store(true) }, serve
	}
	return func(i int) {
		if phase == "exchange" || phase == "retry" && i == 1 {
			disconnect()
		}
	}, serve
}

// Replay the response sequence, comparing each request with the one the
// Python transport actually sent, including the retry's authorization.
func taskStub(t *testing.T, dir string, onCall func(int)) *http.Client {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(dir, filepath.Base(t.Name())+".json"))
	if err != nil {
		t.Fatal(err)
	}
	var c updatesCase
	if err = json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	var calls atomic.Int32
	digest := func(b []byte) string { return fmt.Sprintf("%x", sha256.Sum256(b)) }
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		i := int(calls.Add(1)) - 1
		var want providerCall
		if i >= len(c.Then.Effects) || i >= len(c.Given.Providers) || json.Unmarshal(c.Then.Effects[i], &want) != nil {
			t.Error("unexpected provider request")
			w.WriteHeader(599)
			return
		}
		body, readErr := io.ReadAll(r.Body)
		if readErr != nil {
			t.Error(readErr)
		}
		if r.Header.Get("Content-Type") == "application/json" {
			var value any
			decoder := json.NewDecoder(bytes.NewReader(body))
			decoder.UseNumber()
			if decodeErr := decoder.Decode(&value); decodeErr != nil {
				t.Error(decodeErr)
			}
			var buf bytes.Buffer
			enc := json.NewEncoder(&buf)
			enc.SetEscapeHTML(false)
			if encodeErr := enc.Encode(value); encodeErr != nil {
				t.Error(encodeErr)
			}
			body = bytes.TrimSpace(buf.Bytes())
		}
		got := providerCall{Origin: r.Header.Get("X-Parity-Origin"), Method: r.Method, Path: r.URL.EscapedPath(), Query: r.URL.RawQuery, Content: r.Header.Get("Content-Type"), Auth: digest([]byte(r.Header.Get("Authorization"))), Body: digest(body)}
		if got != want {
			t.Errorf("provider call %d: got %+v want %+v", i, got, want)
		}
		if onCall != nil {
			onCall(i)
		}
		reply := c.Given.Providers[i].Respond
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(reply.Status)
		if _, writeErr := w.Write(reply.JSON); writeErr != nil {
			t.Error(writeErr)
		}
	}))
	t.Cleanup(func() {
		server.Close()
		if int(calls.Load()) != len(c.Then.Effects) {
			t.Errorf("got %d calls, Python made %d", calls.Load(), len(c.Then.Effects))
		}
	})
	target, err := url.Parse(server.URL)
	if err != nil {
		t.Fatal(err)
	}
	return &http.Client{Transport: taskTransport{target}}
}

func taskReplay(t *testing.T, unit string) {
	t.Helper()
	dir := unpackCases(t, unit)
	replay(t, dir, func(t *testing.T, e env) apix.Unit {
		t.Helper()
		p := taskintegrationsstore.Providers{Store: taskintegrationsstore.New(e.Docs, nil, nil, nil), Client: taskStub(t, dir, e.ProviderCall), Clock: e.Clock, ClientID: e.Variables["ASANA_CLIENT_ID"], ClientSecret: e.Variables["ASANA_CLIENT_SECRET"], GoogleID: e.Variables["GOOGLE_TASKS_CLIENT_ID"], GoogleSecret: e.Variables["GOOGLE_TASKS_CLIENT_SECRET"]}
		switch unit {
		case "task-callback":
			env := e.Variables
			return integrations.TaskCallbackUnit(oauth.Callbacks{Docs: e.Docs, Redis: e.Redis, Clock: p.Clock, Client: p.Client, BaseURL: env["BASE_API_URL"],
				ClientID: p.ClientID, ClientSecret: p.ClientSecret, GoogleID: p.GoogleID, GoogleSecret: p.GoogleSecret,
				TodoistID: env["TODOIST_CLIENT_ID"], TodoistSecret: env["TODOIST_CLIENT_SECRET"], ClickUpID: env["CLICKUP_CLIENT_ID"], ClickUpSecret: env["CLICKUP_CLIENT_SECRET"]})
		case "integration-callback":
			g := integrationsstore.Google{Docs: e.Docs, Redis: e.Redis, Clock: e.Clock, Transport: p.Client.Transport, Base: e.Variables["BASE_API_URL"], Client: e.Variables["GOOGLE_CLIENT_ID"], Secret: e.Variables["GOOGLE_CLIENT_SECRET"]}
			return integrations.CallbackUnit(g, g.Base != "" && g.Client != "" && g.Secret != "")
		case "task-asana":
			return taskintegrations.AsanaUnit(p)
		case "task-clickup":
			return taskintegrations.ClickUpUnit(p)
		default:
			return taskintegrations.ProviderUnit(p)
		}
	})
}

func TestTaskClickUpPython(t *testing.T) { taskReplay(t, "task-clickup") }

func TestTaskAsanaPython(t *testing.T) { taskReplay(t, "task-asana") }

func TestTaskProviderPython(t *testing.T) { taskReplay(t, "task-provider") }

func TestTaskCallbackPython(t *testing.T) { taskReplay(t, "task-callback") }

func TestIntegrationCallbackPython(t *testing.T) { taskReplay(t, "integration-callback") }

// Python includes the Redis driver's exception text in the HTTP response.
// Supply the same fault at the port after verifying the actual outage.
type unavailableState struct {
	taskintegrationsstore.GoogleState
}

func (s unavailableState) Issue(ctx context.Context, c apix.Call, k, id, uri string, at time.Time) (string, error) {
	v, err := s.GoogleState.Issue(ctx, c, k, id, uri, at)
	if err == nil {
		return v, nil
	}
	var failure *redisx.CallError
	if !errors.As(err, &failure) || failure.Code != "dial" {
		return "", err
	}
	const fault = "FakeRedis is emulating a connection error."
	return "", errors.New(fault)
}

func TestIntegrationURLPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "integration-url"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		state := taskintegrationsstore.GoogleState{Redis: e.Redis}
		var source integrations.OAuthState = state
		if strings.HasSuffix(t.Name(), "-redis-down") {
			source = unavailableState{state}
		}
		return integrations.URLUnit(source, e.Clock, e.Variables["BASE_API_URL"], e.Variables["GOOGLE_CLIENT_ID"])
	})
}
