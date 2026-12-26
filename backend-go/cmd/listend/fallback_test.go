package main

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

type fallbackTrace struct {
	Attempts  []string           `json:"attempts"`
	Language  string             `json:"language"`
	Path      string             `json:"path"`
	Responses []string           `json:"responses"`
	Sent      []string           `json:"sent"`
	Batches   [][]soniox.Segment `json:"batches"`
}

func TestConnectFallback(t *testing.T) {
	var rows []fallbackTrace
	data, err := os.ReadFile("testdata/fallback.json")
	if err != nil || json.Unmarshal(data, &rows) != nil || len(rows) != 3 {
		t.Fatal(err)
	}
	for _, row := range rows {
		t.Run(row.Attempts[0]+row.Language, func(t *testing.T) { row.check(t) })
	}
}

func (row fallbackTrace) check(t *testing.T) {
	t.Helper()
	f := replayRigFor(t, row.Language)
	l := f.localLive
	l.receipts = redistest.Open(t, os.Getenv)
	var rejected atomic.Int32
	first := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		rejected.Add(1)
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer first.Close()
	ready := row.Attempts[1] == "parakeet"
	accepted := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		f.providers.Add(1)
		defer f.providers.Done()
		if rejected.Load() != 1 || r.URL.RequestURI() != row.Path || r.Header.Get("Authorization") != "" {
			t.Error("unexpected provider request")
		}
		p, err := upgrade(w, r, "")
		if err != nil {
			t.Error(err)
			return
		}
		if ready {
			if err = p.WriteMessage(websocket.TextMessage, []byte(`{"type":"ready"}`)); err != nil {
				t.Error(err)
			}
		}
		f.mock <- p
	}))
	defer accepted.Close()
	a, b := netip.MustParseAddrPort(first.Listener.Addr().String()), netip.MustParseAddrPort(accepted.Listener.Addr().String())
	l.peers = [2]replayPeer{{row.Attempts[0], a}, {row.Attempts[1], b}}
	c := dialRelay(t, f.url+strings.Replace(batchPath, "language=en", "language="+row.Language, 1), f.header)
	defer closeQuietly(c)
	var p *websocket.Conn
	select {
	case p = <-f.mock:
		defer closeQuietly(p)
	case <-time.After(4 * time.Second):
		t.Fatal("no fallback")
	}
	pcm := bytes.Repeat([]byte{1, 0}, 16000)
	send(t, c, websocket.BinaryMessage, pcm)
	if row.Sent[0] != "pcm" || !bytes.Equal(readReplay(t, p, websocket.BinaryMessage), pcm) {
		t.Fatal("wrong PCM")
	}
	check := liveRun{service: row.Attempts[1]}
	var batches [][]soniox.Segment
	for _, raw := range row.Responses {
		out, err := check.fallbackResponse([]byte(raw))
		if err != nil {
			t.Fatal(err)
		}
		batches = append(batches, out.Batches...)
		send(t, p, websocket.TextMessage, []byte(raw))
	}
	sameTrace(t, batches, row.Batches)
	var projected []map[string]any
	if json.Unmarshal(readReplay(t, c, websocket.TextMessage), &projected) != nil || len(projected) != 1 || projected[0]["text"] != "Test" || projected[0]["stt_provider"] != row.Attempts[1] {
		t.Fatalf("projection %v", projected)
	}
	if err := c.WriteJSON(map[string]any{"type": "end_checkpoint", "version": 1, "end_id": endID}); err != nil {
		t.Fatal(err)
	}
	status := "unsupported"
	if ready {
		sameTrace(t, string(readReplay(t, p, websocket.TextMessage)), row.Sent[1])
		send(t, p, websocket.TextMessage, []byte(`{"type":"flushed"}`))
		status = "drained"
	}
	var ack map[string]any
	if json.Unmarshal(readReplay(t, c, websocket.TextMessage), &ack) != nil || ack["status"] != status {
		t.Fatal(ack)
	}
	closeQuietly(c)
	sameTrace(t, string(readReplay(t, p, websocket.TextMessage)), row.Sent[len(row.Sent)-1])
	if ready {
		closeQuietly(p)
	} else {
		send(t, p, websocket.TextMessage, []byte(`{"type":"done"}`))
		expectClosed(t, p, 1000)
	}
	f.sessions.Wait()
	f.transcript(t, "Test")
	if f.proxied.Load() != 0 {
		t.Fatal("unexpected proxy")
	}
}
