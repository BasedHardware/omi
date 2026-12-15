package chatstream

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type gateway func(context.Context, apix.Call, Turn, func(Delta) error) (Completion, error)

func (g gateway) Stream(ctx context.Context, c apix.Call, t Turn, emit func(Delta) error) (Completion, error) {
	return g(ctx, c, t, emit)
}

type toolFunc func(context.Context, ToolCall) (string, error)

func (f toolFunc) Execute(ctx context.Context, _ apix.Call, c ToolCall, _ DeviceDispatch) (string, error) {
	return f(ctx, c)
}

type replies chan Reply

func (replies) StreamTarget(context.Context, apix.Call, string) (*string, error) {
	return optional("app"), nil
}
func (r replies) SaveReply(_ context.Context, _ apix.Call, v Reply) error { r <- v; return nil }

func ports(g gateway, r replies) Ports {
	return Ports{Gateway: g, Messages: r, Clock: clock.Fixed{T: time.Unix(1767225600, 123000000)}, ID: func() string { return "reply" }, ToolTimeout: time.Second,
		Tools: toolFunc(func(context.Context, ToolCall) (string, error) { return "found", nil })}
}

func server(t *testing.T, p Ports, finished chan struct{}) *httptest.Server {
	t.Helper()
	u, err := Unit(p)
	if err != nil {
		t.Fatal(err)
	}
	h := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		defer close(finished)
		h.ServeHTTP(w, r)
	}))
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

func TestGoldenStreams(t *testing.T) {
	for _, variant := range []string{"mobile", "desktop"} {
		t.Run(variant, func(t *testing.T) {
			r := make(replies, 2)
			g := func(_ context.Context, c apix.Call, turn Turn, emit func(Delta) error) (Completion, error) {
				if c.Tenant() != "chat-stream-test-user" || c.Err() != nil {
					return Completion{}, errors.New("invalid stream call")
				}
				if turn.Desktop != nil {
					end := invocation("c1")
					end.Usage = &Usage{Prompt: 5, Completion: 3}
					return end, emit(Delta{Text: "Hé\n<&>🌐"})
				}
				if len(turn.Rounds) == 0 {
					return invocation("c1"), emit(Delta{Thought: "Looking", AppID: "app", Text: "Hé\n"})
				}
				prev := turn.Rounds[0]
				if prev.Calls[0].ID != "c1" || prev.Results[0] != "found" || prev.Text != "Hé\n" {
					return Completion{}, errors.New("wrong tool history")
				}
				if err := emit(Delta{Memory: "saved", Text: "<&>🌐<<<FOL"}); err != nil {
					return Completion{}, err
				}
				return Completion{}, emit(Delta{Text: "LOWUP>>>hidden"})
			}
			srv := server(t, ports(g, r), make(chan struct{}))
			path, body := "/v2/messages?chat_session_id=room&app_id=wrong", `{"text":"question"}`
			if variant == "desktop" {
				path, body = "/v2/chat/completions", `{"stream":true,"model":"demo","messages":[{"role":"user","content":"hi"}]}`
			}
			resp := post(t, srv, path, body)
			got, err := io.ReadAll(resp.Body)
			if closeErr := resp.Body.Close(); closeErr != nil {
				t.Error(closeErr)
			}
			if err != nil {
				t.Fatal(err)
			}
			fixture, err := os.ReadFile("testdata/" + variant + ".golden")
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
			if variant == "desktop" {
				if len(r) != 0 || resp.Header.Get("Cache-Control") != "no-cache" {
					t.Fatal("unexpected desktop state")
				}
			} else if len(r) != 1 || (<-r).Text != "Hé\n<&>🌐" {
				t.Fatal("wrong mobile save")
			}
		})
	}
}

func wait(t *testing.T, ch <-chan struct{}) {
	t.Helper()
	select {
	case <-ch:
	case <-time.After(2 * time.Second):
		t.Fatal("stream did not make progress")
	}
}

func TestFlushAndDisconnect(t *testing.T) {
	for _, block := range []string{"gateway", "tool"} {
		t.Run(block, func(t *testing.T) {
			ready, entered, exited, finished := make(chan struct{}), make(chan struct{}), make(chan struct{}), make(chan struct{})
			stall := func(ctx context.Context) error {
				close(entered)
				defer close(exited)
				<-ctx.Done()
				return ctx.Err()
			}
			r := make(replies, 1)
			p := ports(func(ctx context.Context, _ apix.Call, _ Turn, emit func(Delta) error) (Completion, error) {
				select {
				case <-ready:
				case <-ctx.Done():
					return Completion{}, ctx.Err()
				}
				if err := emit(Delta{Text: "first"}); err != nil {
					return Completion{}, err
				}
				if block == "tool" {
					return invocation("c1"), nil
				}
				return Completion{}, stall(ctx)
			}, r)
			p.ToolTimeout = time.Minute
			p.Tools = toolFunc(func(ctx context.Context, _ ToolCall) (string, error) { return "", stall(ctx) })
			resp := post(t, server(t, p, finished), "/v2/messages", `{"text":"q"}`)
			reader := bufio.NewReader(resp.Body)
			for _, frame := range []string{"think: Preparing response…\n\n", "data: first\n\n"} {
				buf := make([]byte, len(frame))
				if _, err := io.ReadFull(reader, buf); err != nil || string(buf) != frame {
					t.Fatalf("missing flush %q %v", buf, err)
				}
				if strings.HasPrefix(frame, "think") {
					close(ready)
				}
			}
			wait(t, entered)
			if err := resp.Body.Close(); err != nil {
				t.Fatal(err)
			}
			wait(t, exited)
			wait(t, finished)
			if len(r) != 0 {
				t.Fatal("saved incomplete reply")
			}
		})
	}
}

type buffer struct{ strings.Builder }

func (*buffer) Flush() error { return nil }

func TestToolTimeoutAndBound(t *testing.T) {
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	calls := 0
	p := ports(func(_ context.Context, _ apix.Call, turn Turn, _ func(Delta) error) (Completion, error) {
		calls++
		if calls == 2 && turn.Rounds[0].Results[0] != "Tool timed out." {
			t.Fatal("missing timeout result")
		}
		return invocation(fmt.Sprint(calls)), nil
	}, make(replies, 1))
	p.ToolTimeout = time.Millisecond
	p.Tools = toolFunc(func(ctx context.Context, _ ToolCall) (string, error) { <-ctx.Done(); return "", ctx.Err() })
	var w buffer
	err := p.mobile(ctx, c, Turn{}, &stream{check: ctx.Err, w: &w})
	if err == nil || calls != maxRounds || !strings.Contains(w.String(), "error: "+failure+"\n\ndone: ") {
		t.Fatalf("rounds %d err %v wire %s", calls, err, w.String())
	}
}
