package main

import (
	"bytes"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/gorilla/websocket"
)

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
	if err = conn.SetReadDeadline(time.Now().Add(3 * time.Second)); err != nil {
		t.Fatal(err)
	}
	if err = conn.WriteMessage(websocket.TextMessage, text); err != nil {
		t.Fatal(err)
	}
	kind, body, err := conn.ReadMessage()
	if err != nil || kind != websocket.TextMessage || !bytes.Equal(body, text) {
		t.Fatalf("echo: kind=%d len=%d err=%v", kind, len(body), err)
	}
}
