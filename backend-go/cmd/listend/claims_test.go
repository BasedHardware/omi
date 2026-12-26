package main

import (
	"encoding/base64"
	"encoding/json"
	"net/http"
	"os"
	"testing"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/lep"
)

func TestEdgeClaimOrderMatchesPython(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("testdata/claims.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Text       string `json:"text"`
		Alone      string `json:"alone"`
		AfterFirst string `json:"after_first"`
	}
	if err = json.Unmarshal(data, &cases); err != nil || len(cases) == 0 {
		t.Fatalf("claims: %v", err)
	}
	// Replay the recorded effect of text Python sees, then apply the LEP
	// override as receive_data does. Never parse Python-only JSON in Go.
	effects := make(map[string]string)
	for _, c := range cases {
		effects[c.Text] = c.Alone
	}
	captured := make(chan listenMessage, 4)
	server, _ := testRelay(t, func(w http.ResponseWriter, r *http.Request) {
		u := websocket.Upgrader{}
		ws, e := u.Upgrade(w, r, nil)
		if e != nil {
			t.Error(e)
			return
		}
		defer closeQuietly(ws)
		for {
			k, b, readErr := ws.ReadMessage()
			if readErr != nil {
				return
			}
			select {
			case captured <- listenMessage{k, b}:
			case <-r.Context().Done():
				return
			}
		}
	}, 100)
	payload := base64.RawURLEncoding.EncodeToString([]byte(`{"sub":"test"}`))
	conn := dialRelay(t, server.URL+"/v4/listen", http.Header{"Authorization": {"Bearer e30." + payload + ".test"}})
	for _, c := range cases {
		send(t, conn, websocket.TextMessage, []byte(cases[0].Text))
		send(t, conn, websocket.TextMessage, []byte(c.Text))
		for _, want := range []string{c.AfterFirst, ""} {
			send(t, conn, websocket.BinaryMessage, []byte{1})
			if got := nextClaim(t, captured, effects); got != want {
				t.Errorf("%s: got %q want %q", c.Text, got, want)
			}
		}
	}
}

func nextClaim(t *testing.T, captured <-chan listenMessage, effects map[string]string) string {
	t.Helper()
	var pending string
	for {
		msg := take(t, captured)
		if msg.kind == websocket.TextMessage {
			effect, ok := effects[string(msg.data)]
			if !ok {
				t.Fatal("changed text")
			}
			if effect != "" {
				pending = effect
			}
			continue
		}
		b, err := lep.Decode(msg.data)
		if err != nil || len(b.Frames) != 1 {
			t.Fatalf("batch: %v", err)
		}
		if claim := b.Frames[0].Claim; len(claim) > 0 {
			if effects[string(claim)] == "" {
				t.Fatal("invalid folded claim")
			}
			return effects[string(claim)]
		}
		return pending
	}
}
