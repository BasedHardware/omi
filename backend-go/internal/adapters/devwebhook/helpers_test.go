package devwebhook

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// waitClock fires every wait at once and records what was asked for.
type waitClock struct {
	mu    sync.Mutex
	now   time.Time
	waits []time.Duration
}

func (c *waitClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

func (c *waitClock) After(d time.Duration) <-chan time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.waits = append(c.waits, d)
	ch := make(chan time.Time, 1)
	ch <- c.now
	return ch
}

func (c *waitClock) asked() []time.Duration {
	c.mu.Lock()
	defer c.mu.Unlock()
	return append([]time.Duration(nil), c.waits...)
}

type note struct{ uid, title, body string }

type recorder struct {
	mu       sync.Mutex
	notes    []note
	outcomes []Outcome
	attempts []string
}

func (r *recorder) Notify(_ context.Context, uid, title, body string) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.notes = append(r.notes, note{uid, title, body})
	return nil
}

func (r *recorder) Delivery(_ Webhook, o Outcome) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.outcomes = append(r.outcomes, o)
}

func (r *recorder) Attempt(_ Webhook, result string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.attempts = append(r.attempts, result)
}

func (r *recorder) snapshot() ([]note, []Outcome, []string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return append([]note(nil), r.notes...), append([]Outcome(nil), r.outcomes...), append([]string(nil), r.attempts...)
}

// request is what the test endpoint received.
type request struct {
	path, query, contentType, key string
	body                          []byte
}

// endpoint answers each request with the next status (the last repeats) and records it.
type endpoint struct {
	server   *httptest.Server
	mu       sync.Mutex
	got      []request
	statuses []int
	reply    string
}

func newEndpoint(t *testing.T, reply string, statuses ...int) *endpoint {
	t.Helper()
	return startEndpoint(t, httptest.NewTLSServer, reply, statuses...)
}

func startEndpoint(t *testing.T, serve func(http.Handler) *httptest.Server, reply string, statuses ...int) *endpoint {
	t.Helper()
	e := &endpoint{statuses: statuses, reply: reply}
	e.server = serve(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, err := io.ReadAll(r.Body)
		if err != nil {
			t.Error(err)
		}
		e.mu.Lock()
		e.got = append(e.got, request{r.URL.Path, r.URL.RawQuery, r.Header.Get("Content-Type"), r.Header.Get("Idempotency-Key"), body})
		status := e.statuses[min(len(e.got), len(e.statuses))-1]
		e.mu.Unlock()
		w.WriteHeader(status)
		if status == http.StatusNoContent {
			return
		}
		if _, err := io.WriteString(w, e.reply); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(e.server.Close)
	return e
}

func (e *endpoint) requests() []request {
	e.mu.Lock()
	defer e.mu.Unlock()
	return append([]request(nil), e.got...)
}

type bench struct {
	hooks *Webhooks
	redis *redisx.Client
	clock *waitClock
	rec   *recorder
	uid   string
}

// open builds the adapter over the test Redis. A nil transport uses the production
// public-only dialer; tests that must reach a loopback endpoint pass its transport.
func open(t *testing.T, rt http.RoundTripper, cfg Config) bench {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	c := &waitClock{now: time.Date(2026, 12, 9, 10, 0, 0, 123456000, time.UTC)}
	rec := &recorder{}
	var hooks *Webhooks
	var err error
	if rt == nil {
		hooks, err = New(redis, c, rec, rec, cfg)
	} else {
		hooks, err = newWithTransport(redis, c, rec, rec, cfg, rt)
	}
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(hooks.Close)
	return bench{hooks: hooks, redis: redis, clock: c, rec: rec, uid: redistest.Unique(t, "u")}
}

func (b bench) configure(t *testing.T, hook Webhook, status, setting string) {
	t.Helper()
	for key, value := range map[string]string{
		webhookStatusKey(b.uid, hook):  status,
		webhookSettingKey(b.uid, hook): setting,
	} {
		if value == "" {
			continue
		}
		if _, err := b.redis.Do(t.Context(), "SET", key, value, "EX", "300"); err != nil {
			t.Fatal(err)
		}
	}
}

// health reads the realtime transcript webhook's health hash.
func (b bench) health(t *testing.T) map[string]string {
	t.Helper()
	return b.hookHealth(t, RealtimeTranscript)
}

func (b bench) hookHealth(t *testing.T, kind Webhook) map[string]string {
	t.Helper()
	v, err := b.redis.Do(t.Context(), "HGETALL", healthKey(b.uid, kind))
	if err != nil {
		t.Fatal(err)
	}
	out := map[string]string{}
	for i := 0; i+1 < len(v.Items); i += 2 {
		out[v.Items[i].Str] = v.Items[i+1].Str
	}
	return out
}

func (b bench) deadLetters(t *testing.T) []map[string]any {
	t.Helper()
	v, err := b.redis.Do(t.Context(), "LRANGE", "dev_webhook_dlq:"+b.uid, "0", "-1")
	if err != nil {
		t.Fatal(err)
	}
	var out []map[string]any
	for _, item := range v.Items {
		var entry map[string]any
		if err := json.Unmarshal([]byte(item.Str), &entry); err != nil {
			t.Fatal(err)
		}
		entry["raw"] = item.Str
		out = append(out, entry)
	}
	return out
}

func (b bench) status(t *testing.T, hook Webhook) string {
	t.Helper()
	v, _, err := b.redis.Get(t.Context(), webhookStatusKey(b.uid, hook))
	if err != nil {
		t.Fatal(err)
	}
	return v
}
