package listenws

import (
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

func TestPeerReportsEmptyClose(t *testing.T) {
	t.Parallel()
	got := parseClose(&websocket.CloseError{Code: websocket.CloseNoStatusReceived})
	if got.Ending != rules.EndedEmpty || got.Code != 0 {
		t.Fatalf("empty close read as %#v", got)
	}
	if got := parseClose(io.EOF); got.Ending != rules.EndedDropped {
		t.Fatalf("EOF read as %#v", got)
	}
}

type heartbeatClock struct {
	clock.System
	ticks chan time.Time
}

func (c heartbeatClock) After(time.Duration) <-chan time.Time { return c.ticks }

func TestMissedPongUnblocksReader(t *testing.T) {
	t.Parallel()
	wall := heartbeatClock{ticks: make(chan time.Time, 3)}
	received := make(chan *rules.Peer, 1)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		u := websocket.Upgrader{}
		conn, err := u.Upgrade(w, r, nil)
		if err != nil {
			t.Error(err)
			return
		}
		socket := New(conn, wall, func() { t.Error("close failed") })
		session := listen.Session{}
		defer socket.Abort(session)
		_, peer := socket.Receive(session)
		if peer == nil {
			// The text follows the first pong, so the next tick is safe.
			wall.ticks <- wall.Now()
			_, peer = socket.Receive(session)
		}
		received <- peer
	}))
	defer server.Close()
	client, resp, err := websocket.DefaultDialer.Dial("ws"+strings.TrimPrefix(server.URL, "http"), nil)
	if resp != nil {
		if closeErr := resp.Body.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	}
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := client.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	if err = client.SetReadDeadline(wall.Now().Add(2 * time.Second)); err != nil {
		t.Fatal(err)
	}
	pings := 0
	client.SetPingHandler(func(data string) error {
		pings++
		if pings == 1 {
			if writeErr := client.WriteMessage(websocket.PongMessage, []byte(data)); writeErr != nil {
				return writeErr
			}
			return client.WriteMessage(websocket.TextMessage, []byte("alive"))
		}
		wall.ticks <- wall.Now()
		return nil
	})
	wall.ticks <- wall.Now()
	_, _, err = client.ReadMessage()
	if pings != 2 || !websocket.IsCloseError(err, websocket.CloseAbnormalClosure) {
		t.Fatalf("pings=%d, read=%v", pings, err)
	}
	select {
	case peer := <-received:
		if peer == nil || peer.Ending != rules.EndedDropped {
			t.Errorf("unexpected ending %v", peer)
		}
	case <-time.After(time.Second):
		t.Fatal("reader stuck after missed pong")
	}
}

func TestCloseWriteErrors(t *testing.T) {
	t.Parallel()
	failures := 0
	socket := Socket{closeError: func() { failures++ }}
	for _, err := range []error{syscall.EPIPE, syscall.ECONNRESET} {
		socket.recordCloseWrite(err)
	}
	if failures != 2 {
		t.Fatalf("counted %d relay failures, want 2", failures)
	}
	socket.peerClosed.Store(true)
	socket.recordCloseWrite(fmt.Errorf("write: %w", syscall.EPIPE))
	socket.recordCloseWrite(syscall.ECONNRESET)
	if failures != 2 {
		t.Fatal("counted a disconnect during close acknowledgment")
	}
	socket.recordCloseWrite(syscall.ETIMEDOUT)
	if failures != 3 {
		t.Fatal("missed an acknowledgment timeout")
	}
}
