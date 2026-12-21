package workerdclient

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/gpufeed"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type storage struct{ stages atomic.Int32 }

func (s *storage) Fetch(_ context.Context, owner, key string, ref Object, size int64) ([]byte, error) {
	if owner != "owner" || key != "seg" || ref != (Object{"gs://bucket/audio", 42}) || size != 32044 {
		return nil, errors.New("wrong binding")
	}
	return make([]byte, size), nil
}
func (s *storage) Stage(_ context.Context, owner, key string, p []byte) (Object, error) {
	if owner != "owner" || key != "seg" || !json.Valid(p) {
		return Object{}, errors.New("wrong result binding")
	}
	s.stages.Add(1)
	return Object{"gs://bucket/result", 77}, nil
}

const (
	allow   = `{"version":1,"allowed":["seg"],"held_reason":{},"retry_after":{}}`
	success = `{"outcome":"success","payload":{"audio_seconds":1,"speech_seconds":0.5,"words":[{"word":"test"}]}}`
)

type fixture struct {
	mu      sync.Mutex
	calls   map[string]int
	remotes map[string]bool
	store   storage
	client  *Client
}

func (f *fixture) count(action string) int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.calls[action]
}

func server(t *testing.T, override func(string, int, map[string]any) (int, string)) *fixture {
	t.Helper()
	f := &fixture{calls: map[string]int{}, remotes: map[string]bool{}}
	s := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var body map[string]any
		action, ok := strings.CutPrefix(r.URL.Path, "/internal/batch/compute/")
		if !ok || r.Method != http.MethodPost || r.Header.Get("Authorization") != "Bearer test" || json.NewDecoder(r.Body).Decode(&body) != nil || body["version"] != float64(1) {
			t.Error("invalid HTTP envelope")
		}
		f.mu.Lock()
		f.calls[action]++
		if r.Header.Get("X-Omi-First-GPU-Check") == "1" {
			if action != "recheck" || f.calls[action] != 1 {
				t.Error("unexpected first-check evidence")
			}
			f.calls["first"]++
		}
		call := f.calls[action]
		f.remotes[r.RemoteAddr] = true
		f.mu.Unlock()
		id := body
		if action == "authorize" || action == "recheck" {
			rows, valid := body["leases"].([]any)
			if !valid || len(rows) != 1 || len(body) != 2 {
				t.Error("invalid grant request")
				return
			}
			id, valid = rows[0].(map[string]any)
			if !valid || len(id) != 5 {
				t.Error("grant identity")
			}
		}
		if action != "pull" && (id["owner_id"] != "owner" || id["engine_epoch"] != float64(3) || id["job_key"] != "bc:5:owner:3:seg" || id["token"] != "91" || id["segment_id"] != "seg") {
			t.Error("incorrect lease identity")
		}
		if action == "pull" && (len(body) != 5 || body["limit"] != float64(1) || body["backfill_slots"] != float64(0) || body["wait_ms"] != float64(250) || body["max_item_seconds"] != float64(1800)) {
			t.Error("bad pull bounds")
		}
		if override != nil {
			if status, text := override(action, call, body); status != 0 {
				w.WriteHeader(status)
				if _, err := fmt.Fprint(w, text); err != nil {
					t.Error(err)
				}
				return
			}
		}
		until := time.Now().UTC().Add(time.Minute).Format(time.RFC3339Nano)
		replies := map[string]string{
			"pull":      fmt.Sprintf(`{"version":1,"leases":[{"owner_id":"owner","engine_epoch":3,"segment_id":"seg","job_key":"bc:5:owner:3:seg","token":"91","attempt":1,"operation":"op","lease_until":%q,"item":{"segment_id":"seg","duration_seconds":1,"unit_kind":"capture_span","priority":0,"fresh_capture":true,"audio":{"uri":"gs://bucket/audio","generation":42},"custody_deadline":%q,"privacy_generation":0,"requires_compute_admission":true,"route":"parakeet","language":"en","funding":"byok"}}]}`, until, until),
			"heartbeat": fmt.Sprintf(`{"version":1,"lease_until":%q}`, until),
			"authorize": allow, "recheck": allow,
			"complete": `{"version":1,"disposition":"result_ready","changed":true}`,
			"defer":    `{"version":1,"disposition":"deferred","changed":true}`,
			"fail":     `{"version":1,"disposition":"retry","changed":true}`,
			"release":  `{"version":1,"disposition":"retry","changed":true}`,
		}
		if replies[action] == "" {
			t.Error("unexpected operation")
		}
		if _, err := fmt.Fprint(w, replies[action]); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(s.Close)
	var err error
	f.client, err = New(s.URL, func(context.Context) (string, error) { return "test", nil }, &f.store, clock.System{}, s.Client().Transport)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(f.client.Close)
	return f
}

func (f *fixture) claim(t *testing.T) (context.Context, *Lease) {
	t.Helper()
	window, err := f.client.Pull(t.Context(), 1, 0)
	if err != nil || len(window.Units) != 1 {
		t.Fatal("pull", err)
	}
	u := window.Units[0]
	if u.ID == 91 || u.Samples != 16000 {
		t.Fatal("credential or size escaped")
	}
	ctx, l, err := window.Claim(t.Context(), u)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(l.Release)
	if _, _, err = window.Claim(t.Context(), u); !errors.Is(err, ErrLost) {
		t.Fatal("duplicated claim")
	}
	return ctx, l
}

func TestGrantRecheckAndPublish(t *testing.T) {
	f := server(t, func(action string, n int, body map[string]any) (int, string) {
		if action == "complete" {
			receipt, ok := body["result"].(map[string]any)
			if !ok || len(body) != 7 || receipt["operation"] != "op" || receipt["speech_seconds"] != 0.5 || receipt["outcome"] != "success" {
				t.Error("invalid completion")
			}
			ref, ok := receipt["object"].(map[string]any)
			if !ok || ref["uri"] != "gs://bucket/result" || ref["generation"] != float64(77) {
				t.Error("invalid staged object")
			}
			if n == 1 {
				return 503, ""
			}
			return 200, `{"version":1,"disposition":"replay_same","changed":false}`
		}
		if action == "recheck" && n == 1 {
			return 503, ""
		}
		return 0, ""
	})
	ctx, l := f.claim(t)
	if _, wav, err := l.FetchDecrypt(ctx); err != nil || !wav {
		t.Fatal("fetch", err)
	}
	if l.Authorize(ctx) != nil || l.Authorize(ctx) == nil {
		t.Fatal("one-shot grant")
	}
	start := time.Now()
	if err := l.RecheckGPU(ctx); err != nil || f.count("first") != 1 || time.Since(start) < 45*time.Millisecond {
		t.Fatal("missing bounded backoff", err)
	}
	if err := l.Publish(ctx, gpufeed.Reply{Result: json.RawMessage(success)}); err != nil {
		t.Fatal(err)
	}
	if f.count("authorize") != 1 || f.count("recheck") != 4 || f.count("complete") != 2 || f.store.stages.Load() != 1 {
		t.Fatal("unsafe retry")
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if len(f.remotes) != 1 {
		t.Error("connection was not reused")
	}
}

func TestHeartbeatLossCancels(t *testing.T) {
	for _, status := range []int{409, 410} {
		t.Run(fmt.Sprint(status), func(t *testing.T) {
			f := server(t, func(action string, n int, _ map[string]any) (int, string) {
				if action != "heartbeat" {
					return 0, ""
				}
				if n > 1 {
					return status, ""
				}
				return 200, fmt.Sprintf(`{"version":1,"lease_until":%q}`, time.Now().UTC().Add(450*time.Millisecond).Format(time.RFC3339Nano))
			})
			ctx, l := f.claim(t)
			if err := l.Authorize(ctx); err != nil {
				t.Fatal(err)
			}
			select {
			case <-ctx.Done():
			case <-time.After(2 * time.Second):
				t.Fatal("lease not canceled")
			}
			if l.Publish(ctx, gpufeed.Reply{Result: json.RawMessage(success)}) == nil || f.store.stages.Load() != 0 || f.count("complete") != 0 {
				t.Fatal("published after loss")
			}
		})
	}
}

func TestRefusalAndRevocation(t *testing.T) {
	for _, tc := range []struct {
		action       string
		call, status int
		body         string
		stages       int32
	}{
		{"authorize", 1, 503, "", 0},
		{"authorize", 1, 200, `{"version":1,"allowed":[],"held_reason":{"seg":"privacy"},"retry_after":{}}`, 0},
		{"recheck", 1, 200, `{"version":1,"allowed":[],"held_reason":{},"retry_after":{}}`, 0},
		{"recheck", 1, 200, `{"version":1,"allowed":["seg"],"held_reason":{"seg":"revoked"},"retry_after":{}}`, 0},
		{"recheck", 1, 404, "", 0},
		{"recheck", 2, 410, "", 1},
	} {
		t.Run(tc.action, func(t *testing.T) {
			f := server(t, func(action string, n int, _ map[string]any) (int, string) {
				if action == tc.action && n == tc.call {
					return tc.status, tc.body
				}
				return 0, ""
			})
			ctx, l := f.claim(t)
			err := l.Authorize(ctx)
			if err == nil {
				err = l.Publish(ctx, gpufeed.Reply{Result: json.RawMessage(success)})
			}
			if err == nil || ctx.Err() == nil || f.count("authorize") != 1 || f.count("complete") != 0 || f.store.stages.Load() != tc.stages {
				t.Fatal("refusal was not terminal")
			}
		})
	}
}

func TestDeferFailRelease(t *testing.T) {
	f := server(t, func(action string, n int, body map[string]any) (int, string) {
		if action == "authorize" && n == 1 {
			return 200, `{"version":1,"allowed":[],"held_reason":{"seg":"held"},"retry_after":{"seg":7}}`
		}
		if action == "defer" && (body["retry_after_s"] != float64(7) || body["held_reason"] != "held" || body["admission_refused"] != true) {
			t.Error("wrong defer")
		}
		if action == "fail" && body["padded_retry"] != "empty" {
			t.Error("lost failure evidence")
		}
		return 0, ""
	})
	ctx, l := f.claim(t)
	if l.Authorize(ctx) == nil || f.count("defer") != 1 {
		t.Fatal("missing defer")
	}
	ctx, l = f.claim(t)
	if l.Authorize(ctx) != nil || l.Publish(ctx, gpufeed.Reply{Result: json.RawMessage(`{"outcome":"fail","evidence":{"padded_retry":"empty"}}`)}) == nil || f.count("fail") != 1 {
		t.Fatal("missing failure")
	}
	w, err := f.client.Pull(t.Context(), 1, 0)
	if err != nil || w.Close(t.Context()) != nil || f.count("release") != 1 || f.store.stages.Load() != 0 {
		t.Fatal("unclaimed release")
	}
}

func TestRequireRecheckBeforeSpending(t *testing.T) {
	for _, status := range []int{400, 404, 403} {
		t.Run(fmt.Sprint(status), func(t *testing.T) {
			s := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				var request struct {
					Version int        `json:"version"`
					Leases  []identity `json:"leases"`
				}
				if r.URL.Path != "/internal/batch/compute/recheck" || json.NewDecoder(r.Body).Decode(&request) != nil || request.Version != 1 || request.Leases == nil || len(request.Leases) != 0 {
					t.Error("unsafe capability probe")
				}
				w.WriteHeader(status)
				if _, err := fmt.Fprint(w, `{"version":1,"error":"Bad Request"}`); err != nil {
					t.Error(err)
				}
			}))
			defer s.Close()
			c, err := New(s.URL, func(context.Context) (string, error) { return "test", nil }, &storage{}, clock.System{}, s.Client().Transport)
			if err != nil {
				t.Fatal(err)
			}
			defer c.Close()
			if (c.RequireRecheck(t.Context()) == nil) != (status == 400) {
				t.Fatal("incorrect route decision")
			}
		})
	}
}
