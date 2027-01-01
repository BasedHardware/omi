package chatstream

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type gateway func(context.Context, apix.Call, Turn, func(Delta) error) (Completion, error)

func (g gateway) Stream(ctx context.Context, c apix.Call, t Turn, emit func(Delta) error) (Completion, error) {
	return g(ctx, c, t, emit)
}

func ports(g gateway) Ports {
	return Ports{Gateway: g, Clock: clock.Fixed{T: time.Unix(1767225600, 123000000)}, ID: func() string { return "reply" }}
}

func server(t *testing.T, p Ports) *httptest.Server {
	t.Helper()
	u, err := Unit(p)
	if err != nil {
		t.Fatal(err)
	}
	h := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	srv := httptest.NewServer(h)
	t.Cleanup(srv.Close)
	return srv
}

func post(t *testing.T, srv *httptest.Server, path, body string) *http.Response {
	t.Helper()
	req, err := http.NewRequestWithContext(t.Context(), http.MethodPost, srv.URL+path, strings.NewReader(body))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Authorization", apitest.Bearer("chat-stream-test-user"))
	req.Header.Set("Content-Type", "application/json")
	client := srv.Client()
	client.Timeout = 5 * time.Second
	resp, err := client.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	if resp.StatusCode != http.StatusOK || resp.Header.Get("Content-Type") != "text/event-stream; charset=utf-8" {
		b, readErr := io.ReadAll(resp.Body)
		if closeErr := resp.Body.Close(); closeErr != nil {
			t.Error(closeErr)
		}
		if readErr != nil {
			t.Fatal(readErr)
		}
		t.Fatalf("unexpected response %d %v %s", resp.StatusCode, resp.Header, b)
	}
	return resp
}

func invocation(id string) Completion {
	return Completion{Calls: []ToolCall{{ID: id, Name: "find", Arguments: []byte("{}")}}}
}

func TestDesktopStream(t *testing.T) {
	g := func(_ context.Context, c apix.Call, turn Turn, emit func(Delta) error) (Completion, error) {
		if c.Tenant() != "chat-stream-test-user" || c.Err() != nil || turn.Desktop == nil {
			return Completion{}, errors.New("invalid stream call")
		}
		end := invocation("c1")
		end.Usage = &Usage{Prompt: 5, Completion: 3}
		return end, emit(Delta{Text: "Hé\n<&>🌐"})
	}
	srv := server(t, ports(g))
	resp := post(t, srv, "/v2/chat/completions", `{"stream":true,"model":"demo","messages":[{"role":"user","content":"hi"}]}`)
	got, err := io.ReadAll(resp.Body)
	if closeErr := resp.Body.Close(); closeErr != nil {
		t.Error(closeErr)
	}
	if err != nil {
		t.Fatal(err)
	}
	fixture, err := os.ReadFile("testdata/desktop.golden")
	if err != nil {
		t.Fatal(err)
	}
	var want string
	if err = json.Unmarshal(fixture, &want); err != nil {
		t.Fatal(err)
	}
	if string(got) != want {
		t.Fatalf("got %s\nwant %s", got, want)
	}
	if resp.Header.Get("Cache-Control") != "no-cache" {
		t.Fatal("unexpected cache policy")
	}
}

type buffer struct{ strings.Builder }

func (*buffer) Flush() error { return nil }
