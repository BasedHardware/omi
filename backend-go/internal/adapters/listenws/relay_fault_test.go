package listenws

import (
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

func loopback(t *testing.T, wall heartbeatClock) (*websocket.Conn, *Socket) {
	t.Helper()
	accepted := make(chan *websocket.Conn, 1)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		u := websocket.Upgrader{}
		conn, err := u.Upgrade(w, r, nil)
		if err != nil {
			t.Error(err)
			return
		}
		accepted <- conn
	}))
	defer server.Close()
	peer, resp, err := websocket.DefaultDialer.DialContext(t.Context(), "ws"+strings.TrimPrefix(server.URL, "http"), nil)
	if resp != nil {
		if closeErr := resp.Body.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	}
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := peer.Close(); err != nil {
			t.Error(err)
		}
	})
	if err := peer.NetConn().SetDeadline(wall.Now().Add(5 * time.Second)); err != nil {
		t.Fatal(err)
	}
	return peer, New(<-accepted, wall, func() { t.Error("unexpected close error") })
}

func runRelay(t *testing.T, client, upstream listen.Socket, audio *listen.EdgeAudio) <-chan struct{} {
	t.Helper()
	done := make(chan struct{})
	go func() {
		defer close(done)
		// Freeze coalescing deadlines independently of the socket heartbeats.
		listen.Relay(t.Context(), heartbeatClock{}, client, upstream, audio, func() { t.Error("unexpected control") })
	}()
	return done
}

func awaitSignal(t *testing.T, signal <-chan struct{}, stage string) {
	t.Helper()
	select {
	case <-signal:
	case <-time.After(writeTimeout + 2*time.Second):
		t.Fatalf("stuck waiting for %s", stage)
	}
}

func sendFrame(t *testing.T, peer *websocket.Conn, kind int, data string) {
	t.Helper()
	if err := peer.WriteMessage(kind, []byte(data)); err != nil {
		t.Fatal(err)
	}
}

func wantText(t *testing.T, peer *websocket.Conn, want string) {
	t.Helper()
	kind, data, err := peer.ReadMessage()
	if err != nil || kind != websocket.TextMessage || string(data) != want {
		t.Fatalf("want text %q, got %d %q, %v", want, kind, data, err)
	}
}

func wantClose(t *testing.T, peer *websocket.Conn, code int, reason string) {
	t.Helper()
	kind, data, err := peer.ReadMessage()
	got, ok := errors.AsType[*websocket.CloseError](err)
	if !ok || got.Code != code || got.Text != reason {
		t.Fatalf("want close %d %q, got kind=%d bytes=%d err=%v", code, reason, kind, len(data), err)
	}
}

type pcmDecoder struct{}

func (pcmDecoder) Decode(dst, raw []byte) ([]byte, error) {
	return append(dst, raw...), nil
}

type lateReader struct {
	*Socket
	held, release chan struct{}
}

func (s *lateReader) Receive(session listen.Session) (listen.Message, *rules.Peer) {
	msg, peer := s.Socket.Receive(session)
	if msg.Text {
		close(s.held)
		<-s.release
	}
	return msg, peer
}

func TestPrivacyCloseWithPendingAudioAndLateReadAcrossReconnect(t *testing.T) {
	t.Parallel()
	client, socket := loopback(t, heartbeatClock{})
	python, upstream := loopback(t, heartbeatClock{})
	old := &lateReader{socket, make(chan struct{}), make(chan struct{})}
	release := sync.OnceFunc(func() { close(old.release) })
	defer release()
	audio := &listen.EdgeAudio{Rate: 16000, Decoder: pcmDecoder{}}
	done := runRelay(t, old, upstream, audio)
	sendFrame(t, client, websocket.BinaryMessage, "abcd")
	sendFrame(t, client, websocket.TextMessage, "late")
	// The reader can take the text only after handing the audio to the pump.
	awaitSignal(t, old.held, "old text read")
	const reason = "Conversation was deleted"
	sendFrame(t, python, websocket.CloseMessage, string(websocket.FormatCloseMessage(1008, reason)))
	wantClose(t, client, 1008, reason)
	wantClose(t, python, 1008, reason) // No pending audio before the acknowledgment.
	awaitSignal(t, upstream.stop, "old transport shutdown")

	next, nextSocket := loopback(t, heartbeatClock{})
	nextPython, nextUpstream := loopback(t, heartbeatClock{})
	nextDone := runRelay(t, nextSocket, nextUpstream, audio)
	sendFrame(t, nextPython, websocket.TextMessage, "ready")
	wantText(t, next, "ready")
	release()
	awaitSignal(t, done, "old reader exit")
	sendFrame(t, next, websocket.TextMessage, "fresh")
	wantText(t, nextPython, "fresh")
	sendFrame(t, next, websocket.CloseMessage, "")
	wantClose(t, nextPython, websocket.CloseNoStatusReceived, "")
	awaitSignal(t, nextDone, "reconnect shutdown")
}

func TestHalfOpenClientStalePongDropsBothLegs(t *testing.T) {
	t.Parallel()
	wall := heartbeatClock{ticks: make(chan time.Time, 2)}
	client, socket := loopback(t, wall)
	python, upstream := loopback(t, heartbeatClock{})
	done := runRelay(t, socket, upstream, nil)
	markerSeen := false
	client.SetPingHandler(func(id string) error {
		if id != "1" {
			return errors.New("unexpected second ping")
		}
		if err := client.WriteMessage(websocket.PongMessage, []byte("0")); err != nil {
			return err
		}
		sendFrame(t, client, websocket.TextMessage, "marker")
		// The relay must have read the stale pong before forwarding the marker.
		wantText(t, python, "marker")
		markerSeen = true
		wall.ticks <- wall.Now()
		return nil
	})
	wall.ticks <- wall.Now()
	wantClose(t, client, websocket.CloseAbnormalClosure, "unexpected EOF")
	awaitSignal(t, done, "half-open relay exit")
	if !markerSeen {
		t.Fatal("connection dropped before the stale pong barrier")
	}
	wantClose(t, python, websocket.CloseAbnormalClosure, "unexpected EOF")
}

func TestBackpressureMidFrameBoundsRelayShutdown(t *testing.T) {
	t.Parallel()
	client, socket := loopback(t, heartbeatClock{})
	python, upstream := loopback(t, heartbeatClock{})
	writer, ok := upstream.conn.NetConn().(*net.TCPConn)
	if !ok {
		t.Fatal("expected TCP loopback")
	}
	if err := writer.SetWriteBuffer(4096); err != nil {
		t.Fatal(err)
	}
	reader, ok := python.NetConn().(*net.TCPConn)
	if !ok {
		t.Fatal("expected TCP loopback")
	}
	if err := reader.SetReadBuffer(4096); err != nil {
		t.Fatal(err)
	}
	// Gorilla keeps the write timeout as the error on the subsequent close.
	failures := 0
	upstream.closeError = func() { failures++ }
	done := runRelay(t, socket, upstream, nil)
	sendFrame(t, client, websocket.BinaryMessage, strings.Repeat("x", 1<<20))
	// Stop consuming after the header. The payload cannot fit in either buffer.
	if kind, _, err := python.NextReader(); err != nil || kind != websocket.BinaryMessage {
		t.Fatalf("expected partial binary frame, got %d, %v", kind, err)
	}
	wantClose(t, client, websocket.CloseInternalServerErr, "edge error")
	awaitSignal(t, done, "blocked write shutdown")
	if failures != 1 {
		t.Fatalf("close failures = %d, want one on stalled leg", failures)
	}
}

func TestPythonRestartWaitsForClientAck(t *testing.T) {
	t.Parallel()
	client, socket := loopback(t, heartbeatClock{})
	python, upstream := loopback(t, heartbeatClock{})
	done := runRelay(t, socket, upstream, nil)
	const reason = "server restart"
	payload := string(websocket.FormatCloseMessage(websocket.CloseServiceRestart, reason))
	client.SetCloseHandler(func(int, string) error { return nil }) // delay the echo
	sendFrame(t, client, websocket.BinaryMessage, "tail")
	kind, data, err := python.ReadMessage()
	if err != nil || kind != websocket.BinaryMessage || string(data) != "tail" {
		t.Fatalf("tail before restart: %d %q %v", kind, data, err)
	}
	sendFrame(t, python, websocket.CloseMessage, payload)
	wantClose(t, client, websocket.CloseServiceRestart, reason)
	wantClose(t, python, websocket.CloseServiceRestart, reason)
	select {
	case <-done:
		t.Fatal("relay aborted the client before it could acknowledge 1012")
	case <-time.After(50 * time.Millisecond):
	}
	sendFrame(t, client, websocket.CloseMessage, payload)
	awaitSignal(t, done, "client acknowledgment")
	if !socket.peerClosed.Load() {
		t.Fatal("client echo was not read")
	}
}
