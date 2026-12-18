package main

import (
	"bytes"
	"encoding/base64"
	"errors"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"testing/synctest"
	"time"

	"github.com/gorilla/websocket"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/lep"
)

func testRelay(t *testing.T, upstream http.HandlerFunc, percent float64) (*httptest.Server, chan struct{}) {
	t.Helper()
	return testRelayWithModel(t, upstream, percent, "")
}

func testRelayWithModel(t *testing.T, upstream http.HandlerFunc, percent float64, modelPath string) (*httptest.Server, chan struct{}) {
	t.Helper()
	backend := httptest.NewServer(upstream)
	t.Cleanup(backend.Close)
	target, err := url.Parse(wsURL(backend.URL))
	if err != nil {
		t.Fatal(err)
	}
	drain := make(chan struct{})
	cfg := config{upstream: *target, modelPath: modelPath}
	if modelPath != "" {
		cfg.percent = percent
	}
	s, _, err := newServer(cfg, drain)
	if err != nil {
		t.Fatal(err)
	}
	s.percent, s.drainJitter = percent, 0
	server := httptest.NewServer(http.HandlerFunc(s.listen))
	t.Cleanup(func() {
		s.startDrain()
		server.Close()
		s.sessions.Wait()
		if s.model != nil {
			s.model.Close()
		}
	})
	t.Cleanup(func() {
		select {
		case <-drain:
		default:
			close(drain)
		}
	})
	return server, drain
}

func wsURL(httpURL string) string { return "ws" + strings.TrimPrefix(httpURL, "http") }

func TestPassthroughPreservesQueryHeadersAndFrames(t *testing.T) {
	t.Parallel()
	query := "codec=opus&language=%20&language=&raw=%2f"
	server, _ := testRelay(t, func(w http.ResponseWriter, r *http.Request) {
		if r.URL.RawQuery != query || r.Header.Get("Authorization") != "Bearer original" ||
			r.Header.Get("X-Byok-Openai") != "provided" || r.Header.Get("X-Omi-Edge") != "" ||
			r.Header.Get("X-Omi-Via-Lb") != "" {
			t.Error("upstream received different query or headers")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		u := websocket.Upgrader{}
		ws, err := u.Upgrade(w, r, nil)
		if err != nil {
			t.Error(err)
			return
		}
		defer closeQuietly(ws)
		kind, data, err := ws.ReadMessage()
		if err == nil {
			err = ws.WriteMessage(kind, data)
		}
		if err == nil {
			err = ws.WriteControl(websocket.CloseMessage, websocket.FormatCloseMessage(4001, "refresh"),
				time.Now().Add(time.Second))
		}
		if err != nil {
			t.Error(err)
		}
	}, 0)
	headers := http.Header{
		"Authorization": {"Bearer original"}, "X-Byok-Openai": {"provided"},
		"X-Omi-Edge": {"forged"}, "X-Omi-Via-Lb": {"true"},
	}
	conn := dialRelay(t, server.URL+"/v4/listen?"+query, headers)
	raw := []byte{1, 2, 3, 4}
	if err := conn.WriteMessage(websocket.BinaryMessage, raw); err != nil {
		t.Fatal(err)
	}
	kind, body, err := conn.ReadMessage()
	if err != nil || kind != websocket.BinaryMessage || !bytes.Equal(body, raw) {
		t.Fatalf("echo: kind=%d body=%x err=%v", kind, body, err)
	}
	_, _, err = conn.ReadMessage()
	var peer *websocket.CloseError
	if !errors.As(err, &peer) || peer.Code != 4001 || peer.Text != "refresh" {
		t.Fatalf("close: %v", err)
	}
}

func TestEdgeFlushesBeforeTextAndHandlesTiny(t *testing.T) {
	t.Parallel()
	captured := make(chan listenMessage, 4)
	server, _ := testRelay(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Omi-Edge") != "lep1" {
			t.Error("missing LEP1 marker")
		}
		u := websocket.Upgrader{}
		ws, err := u.Upgrade(w, r, nil)
		if err != nil {
			t.Error(err)
			return
		}
		defer closeQuietly(ws)
		if err := ws.WriteMessage(websocket.TextMessage, []byte(`{"type":"edge_control","version":1,"coalesce_ms":200,"vad":false}`)); err != nil {
			t.Error(err)
			return
		}
		for range 3 {
			kind, data, err := ws.ReadMessage()
			if err != nil {
				t.Error(err)
				return
			}
			captured <- listenMessage{kind, data}
		}
	}, 100)
	payload := base64.RawURLEncoding.EncodeToString([]byte(`{"sub":"test"}`))
	conn := dialRelay(t, server.URL+"/v4/listen", http.Header{"Authorization": {"Bearer e30." + payload + ".test"}})
	claim := `{"type":"capture_evidence_frame"}`
	control := `{"type":"end_checkpoint"}`
	send(t, conn, websocket.TextMessage, []byte(claim))
	send(t, conn, websocket.BinaryMessage, []byte{0, 128, 255})
	send(t, conn, websocket.TextMessage, []byte(control))
	send(t, conn, websocket.BinaryMessage, []byte{42})
	first := take(t, captured)
	batch, err := lep.Decode(first.data)
	if err != nil || first.kind != websocket.BinaryMessage || batch.Seq != 0 || len(batch.Frames) != 1 {
		t.Fatalf("first batch: %v %v", batch, err)
	}
	frame := batch.Frames[0]
	if string(frame.Claim) != claim || !bytes.Equal(frame.PCM, []byte{0, 128, 0, 0, 0, 127}) {
		t.Fatalf("decoded frame: %#v", frame)
	}
	text := take(t, captured)
	if text.kind != websocket.TextMessage || string(text.data) != control {
		t.Fatalf("text barrier: %#v", text)
	}
	tiny := take(t, captured)
	batch, err = lep.Decode(tiny.data)
	if err != nil || batch.Kind != lep.KindTiny || batch.Seq != 1 {
		t.Fatalf("tiny batch: %v %v", batch, err)
	}
}

type listenMessage struct {
	kind int
	data []byte
}

func dialRelay(t *testing.T, addr string, headers http.Header) *websocket.Conn {
	t.Helper()
	dial := websocket.Dialer{HandshakeTimeout: 3 * time.Second}
	conn, resp, err := dial.Dial(wsURL(addr), headers)
	if resp != nil {
		t.Cleanup(func() { closeQuietly(resp.Body) })
	}
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { closeQuietly(conn) })
	if err := conn.SetReadDeadline(time.Now().Add(3 * time.Second)); err != nil {
		t.Fatal(err)
	}
	return conn
}

func send(t *testing.T, conn *websocket.Conn, kind int, data []byte) {
	t.Helper()
	if err := conn.WriteMessage(kind, data); err != nil {
		t.Fatal(err)
	}
}

func take(t *testing.T, captured <-chan listenMessage) listenMessage {
	t.Helper()
	select {
	case message := <-captured:
		return message
	case <-time.After(3 * time.Second):
		t.Fatal("upstream did not receive a message")
		return listenMessage{}
	}
}

func TestDrainClosesBothSides(t *testing.T) {
	t.Parallel()
	upstreamEnd := make(chan error, 1)
	server, drain := testRelay(t, func(w http.ResponseWriter, r *http.Request) {
		u := websocket.Upgrader{}
		ws, err := u.Upgrade(w, r, nil)
		if err != nil {
			t.Error(err)
			return
		}
		defer closeQuietly(ws)
		_, _, err = ws.ReadMessage()
		upstreamEnd <- err
	}, 0)
	conn := dialRelay(t, server.URL+"/v4/listen", nil)
	close(drain)
	_, _, err := conn.ReadMessage()
	var peer *websocket.CloseError
	if !errors.As(err, &peer) || peer.Code != websocket.CloseServiceRestart {
		t.Fatalf("client drain: %v", err)
	}
	select {
	case err := <-upstreamEnd:
		if !errors.As(err, &peer) || peer.Code != websocket.CloseGoingAway {
			t.Fatalf("upstream drain: %v", err)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("upstream did not close")
	}
}

func TestExplicitLEP1RefusalFallsBackToPassthrough(t *testing.T) {
	t.Parallel()
	server, _ := testRelay(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Omi-Edge") == "lep1" {
			w.Header().Set("X-Omi-Edge-Refused", "lep1")
			w.WriteHeader(http.StatusForbidden)
			return
		}
		u := websocket.Upgrader{}
		ws, err := u.Upgrade(w, r, nil)
		if err != nil {
			t.Error(err)
			return
		}
		defer closeQuietly(ws)
		kind, data, err := ws.ReadMessage()
		if err == nil {
			err = ws.WriteMessage(kind, data)
		}
		if err != nil {
			t.Error(err)
		}
	}, 100)
	payload := base64.RawURLEncoding.EncodeToString([]byte(`{"sub":"test"}`))
	conn := dialRelay(t, server.URL+"/v4/listen", http.Header{"Authorization": {"Bearer e30." + payload + ".test"}})
	raw := []byte{1, 2, 3}
	send(t, conn, websocket.BinaryMessage, raw)
	kind, data, err := conn.ReadMessage()
	if err != nil || kind != websocket.BinaryMessage || !bytes.Equal(data, raw) {
		t.Fatalf("fallback echo: kind=%d body=%x err=%v", kind, data, err)
	}
}

func TestAuthShadowCountsOnlyMarkedHandshakeDenials(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name    string
		marked  bool
		percent float64
	}{
		{name: "unmarked"},
		{name: "token rejected", marked: true},
		{name: "token rejected after LEP1 refusal", marked: true, percent: 100},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Header.Get("X-Omi-Edge-Auth-Shadow") != "1" {
					t.Error("missing upstream shadow opt-in")
				}
				if r.Header.Get("X-Omi-Edge") == "lep1" {
					w.Header().Set("X-Omi-Edge-Refused", "lep1")
				} else if tc.marked {
					w.Header().Set("X-Omi-Edge-Auth-Verdict", "rejected")
				}
				w.WriteHeader(http.StatusForbidden)
			}))
			defer backend.Close()
			target, err := url.Parse(wsURL(backend.URL))
			if err != nil {
				t.Fatal(err)
			}
			s, registry, err := newServer(config{upstream: *target, project: "test-project"}, nil)
			if err != nil {
				t.Fatal(err)
			}
			s.percent = tc.percent
			request := httptest.NewRequestWithContext(t.Context(), http.MethodGet, listenPath, nil)
			request.Header.Set("Connection", "Upgrade")
			request.Header.Set("Upgrade", "websocket")
			request.Header.Set("Sec-WebSocket-Version", "13")
			request.Header.Set("Sec-WebSocket-Key", base64.StdEncoding.EncodeToString(make([]byte, 16)))
			payload := base64.RawURLEncoding.EncodeToString([]byte(`{"sub":"test"}`))
			request.Header.Set("Authorization", "Bearer e30."+payload+".test")
			response := httptest.NewRecorder()
			s.listen(response, request)
			if response.Code != http.StatusForbidden || response.Header().Get("X-Omi-Edge-Auth-Verdict") != "" {
				t.Fatalf("client refusal: status=%d headers=%v", response.Code, response.Header())
			}
			families, err := registry.Gather()
			if err != nil {
				t.Fatal(err)
			}
			total := float64(0)
			for _, family := range families {
				if family.GetName() == firebaseauth.ShadowMetric {
					for _, metric := range family.GetMetric() {
						total += metric.GetCounter().GetValue()
						if metric.GetCounter().GetValue() > 0 && metric.GetLabel()[0].GetValue() != "agree_deny" {
							t.Errorf("unexpected shadow result: %v", metric)
						}
					}
				}
			}
			if (tc.marked && total != 1) || (!tc.marked && total != 0) {
				t.Fatalf("shadow comparisons=%v, marked=%t", total, tc.marked)
			}
		})
	}
}

func TestCloseAcknowledgedAndRelayed(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name            string
		code            int
		reason          string
		pythonInitiates bool
	}{
		{name: "client", code: websocket.CloseNormalClosure, reason: "finished"},
		{name: "client empty", code: websocket.CloseNoStatusReceived},
		{name: "Python", code: websocket.CloseNormalClosure, reason: "finished", pythonInitiates: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			code, reason := tc.code, tc.reason
			payload := websocket.FormatCloseMessage(code, reason)
			received := make(chan error, 1)
			server, _ := testRelay(t, func(w http.ResponseWriter, r *http.Request) {
				conn, err := upgrade(w, r, "")
				if err == nil {
					defer closeQuietly(conn)
					if tc.pythonInitiates {
						err = conn.WriteMessage(websocket.CloseMessage, payload)
					}
					if err == nil {
						_, _, err = conn.ReadMessage()
					}
				}
				received <- err
			}, 0)
			client := dialRelay(t, server.URL+listenPath, nil)
			if !tc.pythonInitiates {
				send(t, client, websocket.CloseMessage, payload)
			}
			_, _, err := client.ReadMessage()
			check := func(err error) {
				t.Helper()
				peer, ok := errors.AsType[*websocket.CloseError](err)
				if !ok || peer.Code != code || peer.Text != reason {
					t.Errorf("wanted %d %q, got %v", code, reason, err)
				}
			}
			check(err)
			select {
			case err := <-received:
				check(err)
			case <-time.After(3 * time.Second):
				t.Fatal("missing relayed close")
			}
		})
	}
}

func TestAuthShadowAfterAcceptedUpgrade(t *testing.T) {
	t.Parallel()
	release := make(chan struct{})
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		conn, err := upgrade(w, r, "")
		if err != nil {
			t.Error(err)
			return
		}
		defer closeQuietly(conn)
		<-release
		if err := conn.WriteMessage(websocket.CloseMessage, websocket.FormatCloseMessage(1008, "Conversation was deleted")); err != nil {
			t.Error(err)
		}
	}))
	defer backend.Close()
	defer func() {
		select {
		case <-release:
		default:
			close(release)
		}
	}()
	target, err := url.Parse(wsURL(backend.URL))
	if err != nil {
		t.Fatal(err)
	}
	s, registry, err := newServer(config{upstream: *target, project: "test-project"}, nil)
	if err != nil {
		t.Fatal(err)
	}
	server := httptest.NewServer(http.HandlerFunc(s.listen))
	defer server.Close()
	client := dialRelay(t, server.URL+listenPath, nil)
	defer closeQuietly(client)
	deadline := time.Now().Add(3 * time.Second)
	for shadowAcceptances(t, registry) == 0 {
		if time.Now().After(deadline) {
			t.Fatal("no shadow comparison while socket open")
		}
		time.Sleep(10 * time.Millisecond)
	}
	if got := shadowAcceptances(t, registry); got != 1 {
		t.Fatalf("open socket comparisons = %v", got)
	}
	close(release)
	_, _, err = client.ReadMessage()
	if !websocket.IsCloseError(err, 1008) {
		t.Fatal(err)
	}
	s.sessions.Wait()
	if got := shadowAcceptances(t, registry); got != 1 {
		t.Fatalf("comparisons after policy close = %v", got)
	}
}

func shadowAcceptances(t *testing.T, registry *prometheus.Registry) float64 {
	t.Helper()
	families, err := registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	var total float64
	for _, f := range families {
		if f.GetName() == firebaseauth.ShadowMetric {
			for _, m := range f.GetMetric() {
				value := m.GetCounter().GetValue()
				if value != 0 && m.GetLabel()[0].GetValue() != "edge_deny_python_allow" {
					t.Fatalf("unexpected shadow result: %v", m)
				}
				total += value
			}
		}
	}
	return total
}

func TestShadowTimeoutBeforePython(t *testing.T) {
	t.Parallel()
	s, registry, err := newServer(config{project: "test-project"}, nil)
	if err != nil {
		t.Fatal(err)
	}
	synctest.Test(t, func(t *testing.T) {
		o := s.observeAuth(t.Context(), "", listenPath)
		time.Sleep(4 * time.Second)
		synctest.Wait()
		select {
		case <-o.done:
		default:
			t.Fatal("observer still waiting for Python after timeout")
		}
		o.observe(0, firebaseauth.PythonAccepted)
	})
	if got := shadowAcceptances(t, registry); got != 0 {
		t.Fatalf("late verdict counted %v comparisons", got)
	}
}

// Python's listen negotiated permessage-deflate on both legs; the relay must too, or egress grows ~6x.
func TestRelayNegotiatesCompressionOnBothLegs(t *testing.T) {
	t.Parallel()
	upstreamExt := make(chan string, 1)
	server, _ := testRelay(t, func(w http.ResponseWriter, r *http.Request) {
		upstreamExt <- r.Header.Get("Sec-WebSocket-Extensions")
		u := websocket.Upgrader{EnableCompression: true}
		ws, err := u.Upgrade(w, r, nil)
		if err != nil {
			t.Error(err)
			return
		}
		defer closeQuietly(ws)
		kind, data, err := ws.ReadMessage()
		if err == nil {
			err = ws.WriteMessage(kind, data)
		}
		if err != nil {
			t.Error(err)
		}
	}, 0)
	dial := websocket.Dialer{HandshakeTimeout: 3 * time.Second, EnableCompression: true}
	conn, resp, err := dial.Dial(wsURL(server.URL+"/v4/listen"), nil)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { closeQuietly(resp.Body); closeQuietly(conn) })
	if ext := resp.Header.Get("Sec-WebSocket-Extensions"); !strings.Contains(ext, "permessage-deflate") {
		t.Fatalf("client leg did not negotiate compression: %q", ext)
	}
	if ext := <-upstreamExt; !strings.Contains(ext, "permessage-deflate") {
		t.Fatalf("upstream leg did not offer compression: %q", ext)
	}
	text := []byte(strings.Repeat(`{"type":"segment","text":"hello"}`, 64))
	if err := conn.SetReadDeadline(time.Now().Add(3 * time.Second)); err != nil {
		t.Fatal(err)
	}
	if err := conn.WriteMessage(websocket.TextMessage, text); err != nil {
		t.Fatal(err)
	}
	kind, body, err := conn.ReadMessage()
	if err != nil || kind != websocket.TextMessage || !bytes.Equal(body, text) {
		t.Fatalf("echo: kind=%d len=%d err=%v", kind, len(body), err)
	}
}
