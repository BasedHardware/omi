package main

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/coder/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// dialWithSecret opens a trigger stream, sending header as X-Pusher-Secret when set.
func dialWithSecret(t *testing.T, h *harness, header *string) (*websocket.Conn, int) {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), ioTimeout)
	defer cancel()
	opts := &websocket.DialOptions{HTTPHeader: http.Header{}}
	if header != nil {
		opts.HTTPHeader.Set(sharedSecretHeader, *header)
	}
	url := "ws" + strings.TrimPrefix(h.http.URL, "http") + "/v1/trigger/listen?uid=u"
	ws, resp, err := websocket.Dial(ctx, url, opts)
	closeBody(t, resp)
	status := 0
	if resp != nil {
		status = resp.StatusCode
	}
	if err != nil {
		return nil, status
	}
	t.Cleanup(func() {
		if closeErr := ws.CloseNow(); closeErr != nil && !errors.Is(closeErr, net.ErrClosed) {
			t.Logf("close: %v", closeErr)
		}
	})
	return ws, status
}

func TestSharedSecretUnsetAcceptsEveryCaller(t *testing.T) {
	t.Parallel()
	h := startHarness(t, testConfig(), newRecorder(pushd.Settings{}).sinks())
	other := "anything"
	for _, header := range []*string{nil, &other} {
		if ws, status := dialWithSecret(t, h, header); ws == nil || status != http.StatusSwitchingProtocols {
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
		h := startHarness(t, cfg, newRecorder(pushd.Settings{}).sinks())
		if _, status := dialWithSecret(t, h, tc.header); status != tc.want {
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
	h := startHarness(t, cfg, newRecorder(pushd.Settings{}).sinks())
	good := "s3cret-value"
	ws, status := dialWithSecret(t, h, &good)
	if ws == nil || status != http.StatusSwitchingProtocols {
		t.Fatalf("matching secret must upgrade: status %d", status)
	}
	eventually(t, "admitted session", func() bool { return h.srv.sessions() == 1 })
}

func TestSharedSecretMissingOrWrongHeaderIsRefused403BeforeUpgrade(t *testing.T) {
	t.Parallel()
	cfg := testConfig()
	cfg.sharedSecret = []byte("s3cret-value")
	h := startHarness(t, cfg, newRecorder(pushd.Settings{}).sinks())
	empty, wrong, prefix, longer := "", "wrong-value", "s3cret", "s3cret-value-extra"
	for name, header := range map[string]*string{
		"missing": nil, "empty": &empty, "wrong": &wrong, "prefix": &prefix, "longer": &longer,
	} {
		if ws, status := dialWithSecret(t, h, header); ws != nil || status != http.StatusForbidden {
			t.Errorf("%s header: upgraded=%t status=%d, want 403 before upgrade", name, ws != nil, status)
		}
	}
	if h.srv.sessions() != 0 || value(h.m.active) != 0 {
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
