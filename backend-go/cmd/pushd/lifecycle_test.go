package main

import (
	"context"
	"errors"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/http/httptest"
	"runtime"
	"strings"
	"testing"
	"time"

	"github.com/coder/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func TestSlowAudioConsumerNeverStallsCaptureAndDrainIsBounded(t *testing.T) {
	t.Parallel()
	one := 1
	rec := newRecorder(pushd.Settings{WebhookSeconds: &one})
	rec.block = make(chan struct{}) // never released: a dead developer webhook
	cfg := testConfig()
	cfg.drainTimeout = 200 * time.Millisecond
	h := startHarness(t, cfg, rec.sinks())
	ws := h.dial(t, "uid=u&sample_rate=16000")
	second := make([]byte, 32000)
	for i := range 60 { // 60 one-second batches against a 20-item optional queue
		send(t, ws, audioFrame(float64(i), second))
	}
	// The receive loop is still live: a close control round-trips while the sink is stuck.
	send(t, ws, frameOf(pushd.OpProcess, `{"conversation_id":"c","record_close_only":true,"request_id":"r",`+
		`"phase":"commit","watermark":1}`))
	if got := readOne(t, ws); len(got) < 4 || got[0] != 206 {
		t.Fatalf("reply = %q", got)
	}
	if drops := value(h.m.drops.WithLabelValues(pushd.QueueAudioBytes)); drops == 0 {
		t.Fatal("a stuck consumer must evict the oldest optional audio")
	}
	start := time.Now()
	hangUp(t, ws)
	eventually(t, "bounded drain", func() bool { return h.srv.sessions() == 0 })
	// drainTimeout (200 ms) plus the 5 s cancellation grace, with room for a loaded host.
	if waited := time.Since(start); waited > 15*time.Second {
		t.Fatalf("drain took %s", waited)
	}
}

func TestShutdownRefusesNewSocketsClosesOpenOnes1012AndWaitsForFinalization(t *testing.T) {
	t.Parallel()
	rec := newRecorder(pushd.Settings{})
	rec.block = make(chan struct{})
	cfg := testConfig()
	cfg.finalizeTimeout = 30 * time.Second
	h := startHarness(t, cfg, rec.sinks())
	ws := h.dial(t, "uid=u")
	send(t, ws, frameOf(pushd.OpProcess, `{"conversation_id":"c"}`))
	eventually(t, "finalization start", func() bool { return value(h.m.inflight) == 1 })

	ended := make(chan error, 1)
	go func() { ended <- h.srv.shutdown(context.Background()) }()
	if _, code := readUntilClose(t, ws); code != pushd.CloseServiceRestart {
		t.Fatalf("open socket close = %d, want 1012", code)
	}
	if code := h.get(t, "/ready"); code != http.StatusServiceUnavailable {
		t.Fatalf("ready during drain: %d", code)
	}
	select {
	case err := <-ended:
		t.Fatalf("shutdown returned before the finalization finished: %v", err)
	case <-time.After(100 * time.Millisecond):
	}
	close(rec.block)
	if err := <-ended; err != nil {
		t.Fatalf("shutdown: %v", err)
	}
	if _, _, finalized, _ := rec.snapshot(); finalized != 1 {
		t.Fatal("the finalization that outlived its socket did not complete")
	}
}

func TestShutdownReportsAStuckFinalization(t *testing.T) {
	t.Parallel()
	rec := newRecorder(pushd.Settings{})
	rec.block = make(chan struct{})
	defer close(rec.block)
	cfg := testConfig()
	cfg.finalizeTimeout = 50 * time.Millisecond
	h := startHarness(t, cfg, rec.sinks())
	ws := h.dial(t, "uid=u")
	send(t, ws, frameOf(pushd.OpProcess, `{"conversation_id":"c"}`))
	eventually(t, "finalization start", func() bool { return value(h.m.inflight) == 1 })
	if err := h.srv.shutdown(context.Background()); err == nil {
		t.Fatal("a finalization past its deadline must be reported")
	}
}

func TestHealthReadyAndLoopbackOnlyDrain(t *testing.T) {
	t.Parallel()
	h := startHarness(t, testConfig(), newRecorder(pushd.Settings{}).sinks())
	get := func(path string) int { return h.get(t, path) }
	if get("/health") != 200 || get("/ready") != 200 || get("/metrics") != 200 {
		t.Fatal("a serving pod must be healthy and ready")
	}
	remote := httptest.NewRequestWithContext(context.Background(), http.MethodPost, "/__internal/drain", nil)
	remote.RemoteAddr = "10.0.0.7:5555"
	rec := httptest.NewRecorder()
	h.srv.routes(context.Background()).ServeHTTP(rec, remote)
	if rec.Code != http.StatusForbidden || h.srv.draining.Load() {
		t.Fatal("an off-pod peer must not drain the pod")
	}
	if err := requestDrain(t.Context(), strings.TrimPrefix(h.http.URL, "http://127.0.0.1")); err != nil {
		t.Fatalf("pushd drain over loopback: %v", err)
	}
	if get("/ready") != http.StatusServiceUnavailable || get("/health") != 200 {
		t.Fatal("drain must fail readiness and keep liveness")
	}
}

func TestRunServesUntilSignalThenDrains(t *testing.T) {
	t.Parallel()
	cfg := testConfig()
	var listener net.ListenConfig
	ln, err := listener.Listen(context.Background(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	cfg.addr = ln.Addr().String()
	if err := ln.Close(); err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan error, 1)
	m := newMetrics()
	go func() {
		done <- run(ctx, cfg, newRecorder(pushd.Settings{}).sinks(), m, slog.New(slog.NewTextHandler(io.Discard, nil)))
	}()
	url := "ws://" + cfg.addr + "/v1/trigger/listen?uid=u"
	var ws *websocket.Conn
	eventually(t, "listener", func() bool {
		dctx, dcancel := context.WithTimeout(context.Background(), ioTimeout)
		defer dcancel()
		c, resp, err := websocket.Dial(dctx, url, nil)
		closeBody(t, resp)
		ws = c
		return err == nil
	})
	// The upgrade returns before admission; a signal in between is a draining refusal (1001),
	// not the restart close this test is about.
	eventually(t, "admitted session", func() bool { return value(m.active) == 1 })
	cancel()
	if _, code := readUntilClose(t, ws); code != pushd.CloseServiceRestart {
		t.Fatalf("close = %d, want 1012", code)
	}
	if err := <-done; err != nil && !errors.Is(err, context.Canceled) {
		t.Fatalf("run: %v", err)
	}
}

// TestHundredsOfSessionsFitTheMemoryBudget holds 300 live sockets (server and client in
// one process) with audio flowing and checks the heap per socket. 256 MiB at 300 sockets is
// ~870 KiB each; the bound here is far tighter for users with no optional audio consumer.
func TestHundredsOfSessionsFitTheMemoryBudget(t *testing.T) {
	const sockets = 300
	h := startHarness(t, testConfig(), newRecorder(pushd.Settings{}).sinks())
	runtime.GC()
	var before runtime.MemStats
	runtime.ReadMemStats(&before)
	conns := make([]*websocket.Conn, 0, sockets)
	for i := range sockets {
		ws := h.dial(t, "uid=u"+strings.Repeat("x", i%3)+"&sample_rate=16000")
		// Registered at once, so a failure part-way never leaks sockets into later tests.
		t.Cleanup(func() {
			if err := ws.CloseNow(); err != nil && !errors.Is(err, net.ErrClosed) {
				t.Logf("close: %v", err)
			}
		})
		send(t, ws, frameOf(pushd.OpConversationID, "c"))
		send(t, ws, audioFrame(0, make([]byte, 3200)))
		conns = append(conns, ws)
	}
	eventually(t, "all sessions", func() bool { return h.srv.sessions() == sockets })
	runtime.GC()
	var after runtime.MemStats
	runtime.ReadMemStats(&after)
	perSocket := (int64(after.HeapInuse) - int64(before.HeapInuse)) / sockets
	t.Logf("heap per socket (server+client): %d KiB, goroutines %d", perSocket/1024, runtime.NumGoroutine())
	if perSocket > 256<<10 {
		t.Fatalf("heap per socket %d KiB exceeds 256 KiB", perSocket/1024)
	}
	for _, ws := range conns {
		if err := ws.CloseNow(); err != nil {
			t.Logf("close: %v", err)
		}
	}
	eventually(t, "all sessions closed", func() bool { return h.srv.sessions() == 0 })
	if value(h.m.active) != 0 {
		t.Fatal("active gauge leaked")
	}
}

func TestRegisterRejectsLateSocketAfterBeginDrain(t *testing.T) {
	t.Parallel()
	cfg := testConfig()
	cfg.maxSessions = 4
	h := startHarness(t, cfg, newRecorder(pushd.Settings{}).sinks())
	h.srv.beginDrain()
	c := &connection{srv: h.srv}
	code, reason, metricReason := h.srv.register(c)
	if code != pushd.CloseGoingAway || reason != "Server draining" || metricReason != reasonDraining {
		t.Fatalf("late register after beginDrain = (%d, %q, %q), want (1001, Server draining, %q)", code, reason, metricReason, reasonDraining)
	}
	if h.srv.sessions() != 0 {
		t.Fatalf("late socket entered conns during drain: %d", h.srv.sessions())
	}
}
