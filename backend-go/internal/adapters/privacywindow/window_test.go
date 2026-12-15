package privacywindow_test

import (
	"bytes"
	"net"
	"os"
	"regexp"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/privacywindow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
)

func TestKey(t *testing.T) {
	const token = "ab12"
	for database, want := range map[string]string{
		"":        "batch-privacy-write-window:v1:projects/p/databases/(default):ab12",
		"omi-uc1": "batch-privacy-write-window:v1:projects/p/databases/omi-uc1:ab12",
	} {
		if got := privacywindow.New(nil, clock.System{}, "p", database).Key(token); got != want {
			t.Errorf("%q: %s", database, got)
		}
	}
}

func TestInvalidate(t *testing.T) {
	redis := redistest.Open(t, os.Getenv)
	w := privacywindow.New(redis, clock.System{}, "demo-window", "")
	reg := prometheus.NewRegistry()
	const route = "PATCH /v1/users/onboarding"
	meter, err := writeacct.New(reg, map[string][]writeacct.Effect{route: {writeacct.PrivacyWindow, writeacct.PrivacyToken}})
	if err != nil {
		t.Fatal(err)
	}
	token := strings.Repeat("ab", 32)
	key := w.Key(token)
	invalidate := func(commit time.Time) {
		ctx, done := meter.Scope(t.Context(), "PATCH", "/v1/users/onboarding")
		w.Invalidate(ctx, []string{token}, commit)
		done(200)
	}
	read := func() string {
		raw, _, gerr := redis.Get(t.Context(), key)
		if gerr != nil {
			t.Fatal(gerr)
		}
		return raw
	}

	commit := time.Unix(1_765_771_234, 123_456_789)
	invalidate(commit)
	if got := read(); got != "[1765771234123456789, null, null]" {
		t.Fatalf("marker %q", got)
	}
	if ttl, terr := redis.Do(t.Context(), "TTL", key); terr != nil || ttl.Int <= 300 || ttl.Int > 330 {
		t.Fatalf("ttl %d %v", ttl.Int, terr)
	}
	// Same revision, an older one, or a longer (newer) number: kept.
	invalidate(commit)
	invalidate(commit.Add(-time.Nanosecond))
	if serr := redis.SetEX(t.Context(), key, "[99999999999999999999,[1],\"sig\"]", time.Minute); serr != nil {
		t.Fatal(serr)
	}
	invalidate(commit.Add(time.Hour))
	if got := read(); got != "[99999999999999999999,[1],\"sig\"]" {
		t.Fatalf("replaced a newer cell: %q", got)
	}
	// A newer commit replaces a decision written before it.
	if serr := redis.SetEX(t.Context(), key, "[1765771234123456789,[1],\"sig\"]", time.Minute); serr != nil {
		t.Fatal(serr)
	}
	invalidate(commit.Add(time.Nanosecond))
	if got := read(); got != "[1765771234123456790, null, null]" {
		t.Fatalf("newer commit: %q", got)
	}
	// An unreadable cell is left alone.
	if serr := redis.SetEX(t.Context(), key, "garbage", time.Minute); serr != nil {
		t.Fatal(serr)
	}
	invalidate(commit.Add(2 * time.Hour))
	if got := read(); got != "garbage" {
		t.Fatalf("overwrote an unreadable cell: %q", got)
	}

	counts := map[string]float64{}
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, f := range families {
		for _, m := range f.GetMetric() {
			labels := map[string]string{}
			for _, l := range m.GetLabel() {
				labels[l.GetName()] = l.GetValue()
			}
			if f.GetName() == "omi_apid_write_total" && m.GetCounter().GetValue() > 0 {
				counts[labels["store"]+" "+labels["effect"]+" "+labels["outcome"]] = m.GetCounter().GetValue()
			}
		}
	}
	want := map[string]float64{
		"firestore privacy_token committed": 6, "redis privacy_window committed": 2,
		"redis privacy_window skipped_known": 3, "redis privacy_window error": 1,
	}
	if len(counts) != len(want) {
		t.Fatalf("counts %v", counts)
	}
	for k, n := range want {
		if counts[k] != n {
			t.Errorf("%s = %v, want %v (all %v)", k, counts[k], n, counts)
		}
	}
	if !regexp.MustCompile(`^batch-privacy-write-window:v1:projects/demo-window/databases/\(default\):[0-9a-f]{64}$`).MatchString(key) {
		t.Fatalf("key %s", key)
	}
}

type stepClock struct{ t time.Time }

func (c *stepClock) Now() time.Time                       { return c.t }
func (c *stepClock) After(time.Duration) <-chan time.Time { return nil }

// silentRedis accepts connections and never answers; it counts the EVAL commands sent.
type silentRedis struct {
	mu    sync.Mutex
	evals int
}

func (s *silentRedis) serve(l net.Listener) {
	for {
		c, err := l.Accept()
		if err != nil {
			return
		}
		go func() {
			buf := make([]byte, 4096)
			for {
				n, err := c.Read(buf)
				s.mu.Lock()
				s.evals += bytes.Count(buf[:n], []byte("EVAL"))
				s.mu.Unlock()
				if err != nil {
					return
				}
			}
		}()
	}
}

func (s *silentRedis) count() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.evals
}

// A stalled Redis costs one bounded call, then is skipped for the backoff; the commit
// already happened, so the request is never held for the client's 5 s call timeout.
func TestInvalidateBoundedWithBackoff(t *testing.T) {
	l, err := (&net.ListenConfig{}).Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if cerr := l.Close(); cerr != nil {
			t.Error(cerr)
		}
	})
	server := &silentRedis{}
	go server.serve(l)
	client, err := redisx.New(redisx.Config{Addr: l.Addr().String()})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if cerr := client.Close(); cerr != nil {
			t.Error(cerr)
		}
	})
	now := &stepClock{t: time.Unix(1_765_771_234, 0)}
	w := privacywindow.New(client, now, "p", "")
	token := strings.Repeat("cd", 32)
	waitFor := func(want int) {
		t.Helper()
		for range 200 {
			if server.count() == want {
				return
			}
			<-time.After(5 * time.Millisecond)
		}
		t.Fatalf("EVALs %d, want %d", server.count(), want)
	}
	w.Invalidate(t.Context(), []string{token}, now.t)
	waitFor(1)
	now.t = now.t.Add(4 * time.Second)
	w.Invalidate(t.Context(), []string{token}, now.t)
	waitFor(1)
	now.t = now.t.Add(2 * time.Second)
	w.Invalidate(t.Context(), []string{token}, now.t)
	waitFor(2)
}
