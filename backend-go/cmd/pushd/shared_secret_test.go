package main

import (
	"context"
	"errors"
	"log/slog"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/coder/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Keep the WebSocket handshake in memory so parallel tests don't depend on loopback ports.
func sharedSecretServer(t *testing.T, cfg config) (*server, *httptest.Server) {
	t.Helper()
	srv := newServer(cfg, newRecorder(pushd.Settings{}).sinks(), newMetrics(), slog.Default())
	return srv, httptest.NewTestServer(t, srv.routes(t.Context()))
}

// dialWithSecret opens a trigger stream, sending header as X-Pusher-Secret when set.
func dialWithSecret(t *testing.T, ts *httptest.Server, header *string) (*websocket.Conn, int) {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), ioTimeout)
	defer cancel()
	opts := &websocket.DialOptions{HTTPClient: ts.Client(), HTTPHeader: http.Header{}}
	if header != nil {
		opts.HTTPHeader.Set(sharedSecretHeader, *header)
	}
	ws, resp, err := websocket.Dial(ctx, ts.URL+"/v1/trigger/listen?uid=u", opts)
	closeBody(t, resp)
	if err != nil {
		if resp == nil || resp.StatusCode != http.StatusForbidden {
			t.Fatalf("dial trigger stream: %v", err)
		}
		return nil, resp.StatusCode
	}
	t.Cleanup(func() {
		if closeErr := ws.CloseNow(); closeErr != nil && !errors.Is(closeErr, net.ErrClosed) {
			t.Logf("close: %v", closeErr)
		}
	})
	return ws, resp.StatusCode
}

func TestSharedSecretUnsetAcceptsEveryCaller(t *testing.T) {
	t.Parallel()
	_, ts := sharedSecretServer(t, testConfig())
	other := "anything"
	for _, header := range []*string{nil, &other} {
		if ws, status := dialWithSecret(t, ts, header); ws == nil || status != http.StatusSwitchingProtocols {
			t.Fatalf("no configured secret must upgrade: status %d", status)
		}
	}
}

func TestSharedSecretRequired(t *testing.T) {
	t.Parallel()
	good, wrong := "s3cret-value", "wrong-value"
	for _, tc := range []struct {
		required, secret string
		header           *string
		want             int
	}{
		{"true", "", nil, http.StatusForbidden},
		{"  YES ", "", &wrong, http.StatusForbidden},
		{"on", "", nil, http.StatusForbidden},
		{"1", "", nil, http.StatusForbidden},
		{"true", good, &good, http.StatusSwitchingProtocols},
		{"true", good, nil, http.StatusForbidden},
		{"true", good, &wrong, http.StatusForbidden},
		{"false", "", nil, http.StatusSwitchingProtocols},
		{"unknown", "", nil, http.StatusSwitchingProtocols},
	} {
		cfg, err := readConfig(env(map[string]string{
			"PUSHER_SHARED_SECRET_REQUIRED": tc.required,
			"PUSHER_SHARED_SECRET":          tc.secret,
		}))
		if err != nil {
			t.Fatal(err)
		}
		_, ts := sharedSecretServer(t, cfg)
		if _, status := dialWithSecret(t, ts, tc.header); status != tc.want {
			t.Errorf("required=%q configured=%t header=%t: got %d, want %d", tc.required, tc.secret != "", tc.header != nil, status, tc.want)
		}
	}
}

func TestMirrorRefusesMissingRequiredSecret(t *testing.T) {
	t.Parallel()
	cfg := testConfig()
	cfg.sharedSecretRequired = true
	h := startHarness(t, cfg, newRecorder(pushd.Settings{}).sinks())
	req := httptest.NewRequestWithContext(context.Background(), http.MethodGet, mirrorPath+"?mirror_id="+strings.Repeat("1", 32), nil)
	req.Header.Set("X-Mirror-Owner", "u")
	req.Header.Set("X-Mirror-Key", strings.Repeat("0", 64))
	w := httptest.NewRecorder()
	h.http.Config.Handler.ServeHTTP(w, req)
	if w.Code != http.StatusForbidden {
		t.Fatalf("mirror status = %d, want 403", w.Code)
	}
}

func TestSharedSecretMatchingHeaderUpgrades(t *testing.T) {
	t.Parallel()
	cfg := testConfig()
	cfg.sharedSecret = []byte("s3cret-value")
	srv, ts := sharedSecretServer(t, cfg)
	good := "s3cret-value"
	ws, status := dialWithSecret(t, ts, &good)
	if ws == nil || status != http.StatusSwitchingProtocols {
		t.Fatalf("matching secret must upgrade: status %d", status)
	}
	eventually(t, "admitted session", func() bool { return srv.sessions() == 1 })
}

func TestSharedSecretMissingOrWrongHeaderIsRefused403BeforeUpgrade(t *testing.T) {
	t.Parallel()
	cfg := testConfig()
	cfg.sharedSecret = []byte("s3cret-value")
	srv, ts := sharedSecretServer(t, cfg)
	empty, wrong, prefix, longer := "", "wrong-value", "s3cret", "s3cret-value-extra"
	for name, header := range map[string]*string{
		"missing": nil, "empty": &empty, "wrong": &wrong, "prefix": &prefix, "longer": &longer,
	} {
		if ws, status := dialWithSecret(t, ts, header); ws != nil || status != http.StatusForbidden {
			t.Errorf("%s header: upgraded=%t status=%d, want 403 before upgrade", name, ws != nil, status)
		}
	}
	if srv.sessions() != 0 || value(srv.m.active) != 0 {
		t.Fatal("a refused caller must never reach admission")
	}
}

func TestConfigReadsTheOptionalSharedSecret(t *testing.T) {
	t.Parallel()
	for value, want := range map[string]string{"": "", "abc": "abc"} {
		cfg, err := readConfig(env(map[string]string{"PUSHER_SHARED_SECRET": value}))
		if err != nil || string(cfg.sharedSecret) != want {
			t.Errorf("PUSHER_SHARED_SECRET=%q: got %q, %v", value, cfg.sharedSecret, err)
		}
	}
}

// A listener that fails under live sockets must still run the bounded drain: sockets close
// 1012, their queues flush, and the listener error is returned rather than lost.
func TestListenerErrorStillDrainsOpenSocketsAndKeepsTheError(t *testing.T) {
	t.Parallel()
	cfg := testConfig()
	rec := newRecorder(pushd.Settings{})
	h := startHarness(t, cfg, rec.sinks())
	ws := h.dial(t, "uid=u")
	eventually(t, "open socket registration", func() bool { return h.srv.sessions() == 1 })
	listenerErr := errors.New("accept tcp: use of closed network connection")
	served := make(chan error, 1)
	served <- listenerErr
	ended := make(chan error, 1)
	go func() { ended <- serveUntil(context.Background(), h.srv, &http.Server{}, served, cfg) }()
	if _, code := readUntilClose(t, ws); code != pushd.CloseServiceRestart {
		t.Fatalf("open socket close = %d, want 1012 from the drain", code)
	}
	err := <-ended
	if !errors.Is(err, listenerErr) {
		t.Fatalf("serveUntil = %v, want the listener error preserved", err)
	}
	if h.srv.sessions() != 0 || !h.srv.draining.Load() {
		t.Fatal("the drain must finish with no open sockets and readiness failed")
	}
}

func TestServerClosedReturnsWithoutError(t *testing.T) {
	t.Parallel()
	h := startHarness(t, testConfig(), newRecorder(pushd.Settings{}).sinks())
	served := make(chan error, 1)
	served <- http.ErrServerClosed
	if err := serveUntil(context.Background(), h.srv, &http.Server{}, served, testConfig()); err != nil {
		t.Fatalf("serveUntil after ErrServerClosed = %v", err)
	}
}
