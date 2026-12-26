package main

import (
	"encoding/json"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"
	"testing/synctest"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func TestPreStopWaitsForJitterAndAcknowledgement(t *testing.T) {
	t.Parallel()
	synctest.Test(t, func(t *testing.T) {
		cfg, err := readConfig(func(string) (string, bool) { return "", false })
		if err != nil {
			t.Fatal(err)
		}
		s := newServer(cfg, sinks{}, newMetrics(), slog.Default())
		for range 64 {
			s.register(&connection{srv: s})
		}
		h := s.routes(t.Context())
		start := time.Now()
		for range 2 {
			req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/__internal/drain?wait=true", nil)
			req.RemoteAddr = "127.0.0.1:1234"
			w := httptest.NewRecorder()
			h.ServeHTTP(w, req)
			if elapsed := time.Since(start); elapsed < 45*time.Second || elapsed > 225*time.Second || w.Body.String() != `{"status":"draining","open_sockets":0}` {
				t.Fatalf("preStop at %v: %s", elapsed, w.Body)
			}
		}
	})
}

func TestPreStopUsesFullPythonWindow(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("testdata/drain.json")
	if err != nil {
		t.Fatal(err)
	}
	var plan struct {
		Samples      []float64 `json:"samples"`
		Milliseconds []int     `json:"milliseconds"`
	}
	if err = json.Unmarshal(data, &plan); err != nil || len(plan.Milliseconds) != len(plan.Samples) || len(plan.Samples) == 0 {
		t.Fatalf("invalid plan: %v", err)
	}
	synctest.Test(t, func(t *testing.T) {
		cfg := testConfig()
		cfg.jitter = drainJitter(func(string) (string, bool) { return "", false })
		s := newServer(cfg, sinks{}, newMetrics(), slog.Default())
		for range plan.Samples {
			s.register(&connection{srv: s})
		}
		start := time.Now()
		go s.trickle(t.Context(), func() float64 { v := plan.Samples[0]; plan.Samples = plan.Samples[1:]; return v })
		for i, ms := range plan.Milliseconds {
			time.Sleep(time.Duration(ms)*time.Millisecond - time.Since(start) - time.Nanosecond)
			synctest.Wait()
			if n := s.remaining(true); n != i {
				t.Fatalf("before %d ms requested %d, want %d", ms, n, i)
			}
			time.Sleep(time.Nanosecond)
			synctest.Wait()
			if n := s.remaining(true); n != i+1 {
				t.Fatalf("at %d ms requested %d, want %d", ms, n, i+1)
			}
		}
		time.Sleep(25 * time.Second)
	})
}

func TestPreStopClosesBetweenFrames(t *testing.T) {
	t.Parallel()
	h := startHarness(t, testConfig(), newRecorder(pushd.Settings{}).sinks())
	ws := h.dial(t, "uid=u")
	eventually(t, "registered", func() bool { return h.srv.sessions() == 1 })
	h.srv.mu.Lock()
	for c := range h.srv.conns {
		c.restart.Store(true)
	}
	h.srv.mu.Unlock()
	send(t, ws, frameOf(104, `{"conversation_id":"c","record_close_only":true,"request_id":"r","phase":"commit","watermark":1}`))
	if got := readOne(t, ws); len(got) < 4 || got[0] != 206 {
		t.Fatalf("reply %q", got)
	}
	if _, code := readUntilClose(t, ws); code != 1012 {
		t.Fatalf("close %d", code)
	}
}

func TestReceiveStallCountedOnce(t *testing.T) {
	t.Parallel()
	synctest.Test(t, func(t *testing.T) {
		m := newMetrics()
		done := m.observeWork("drain")
		time.Sleep(300 * time.Second)
		synctest.Wait()
		if value(m.stalled.WithLabelValues("drain")) != 1 {
			t.Fatal("no stalled handler")
		}
		done()
		if value(m.stalled.WithLabelValues("drain")) != 0 || value(m.workStalls.WithLabelValues("drain")) != 1 {
			t.Fatal("wrong stall accounting after drain")
		}
	})
}
