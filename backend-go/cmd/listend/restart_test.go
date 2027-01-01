package main

import (
	"errors"
	"net/http"
	"testing"
	"time"

	"github.com/gorilla/websocket"
)

func TestPassRestartReconnectsToReadyPython(t *testing.T) {
	t.Parallel()
	// One service address, two ready endpoints in succession. Keep listend
	// running as the old pod leaves and the client redials the same URL.
	ready := make(chan string, 2)
	ready <- "old"
	ready <- "replacement"
	ack := make(chan error, 1)
	server, _ := testRelay(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Omi-Edge") != "" {
			t.Error("unexpected edge mode")
		}
		pod := <-ready
		conn, err := upgrade(w, r, "")
		if err != nil {
			t.Error(err)
			return
		}
		defer closeQuietly(conn)
		_, data, err := conn.ReadMessage()
		if err == nil {
			err = conn.WriteMessage(websocket.TextMessage, []byte(pod+":"+string(data)))
		}
		if err != nil {
			t.Error(err)
			return
		}
		if pod == "old" {
			err = conn.WriteMessage(websocket.CloseMessage, websocket.FormatCloseMessage(1012, "server restart"))
			if err == nil {
				_, _, err = conn.ReadMessage()
			}
			ack <- err
		}
	}, 0)

	roundTrip := func(frame, want string) *websocket.Conn {
		t.Helper()
		conn := dialRelay(t, server.URL+listenPath, nil)
		send(t, conn, websocket.BinaryMessage, []byte(frame))
		_, echo, err := conn.ReadMessage()
		if err != nil || string(echo) != want {
			t.Fatalf("echo = %q, %v, want %q", echo, err, want)
		}
		return conn
	}
	client := roundTrip("tail", "old:tail")
	_, _, err := client.ReadMessage()
	peer, ok := errors.AsType[*websocket.CloseError](err)
	if !ok || peer.Code != websocket.CloseServiceRestart || peer.Text != "server restart" {
		t.Fatalf("client restart: %v", err)
	}
	select {
	case err := <-ack:
		if !websocket.IsCloseError(err, websocket.CloseServiceRestart) {
			t.Fatalf("Python acknowledgment: %v", err)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("missing Python acknowledgment")
	}
	roundTrip("fresh", "replacement:fresh")
}
