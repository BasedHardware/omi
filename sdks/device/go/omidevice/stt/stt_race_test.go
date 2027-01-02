package stt

import (
	"bytes"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"time"

	"github.com/gorilla/websocket"
)

func TestParakeetReadyAndConcurrentAppendStopRace(t *testing.T) {
	allowReady := make(chan struct{})
	readySent := make(chan struct{})
	gotBinary := make(chan []byte, 64)

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		c, err := upgrader.Upgrade(w, r, nil)
		if err != nil {
			return
		}
		defer c.Close()

		<-allowReady
		if err := c.WriteMessage(websocket.TextMessage, []byte(`{"type":"ready"}`)); err != nil {
			return
		}
		close(readySent)

		for {
			mt, data, err := c.ReadMessage()
			if err != nil {
				return
			}
			if mt == websocket.BinaryMessage {
				gotBinary <- append([]byte(nil), data...)
			}
			if mt == websocket.TextMessage && string(data) == "finalize" {
				return
			}
		}
	}))
	defer srv.Close()

	tr, err := NewParakeet(srv.URL, 16000, nil)
	if err != nil {
		t.Fatalf("NewParakeet: %v", err)
	}

	// Before ready: AppendPCM drops audio and returns nil.
	if err := tr.AppendPCM([]byte{9}); err != nil {
		t.Fatalf("AppendPCM before ready: %v", err)
	}
	select {
	case b := <-gotBinary:
		t.Fatalf("unexpected binary frame before ready: %v", b)
	default:
	}

	close(allowReady)
	<-readySent

	// Wait until the client reader processes the ready frame and delivers PCM.
	deadline := time.Now().Add(2 * time.Second)
	delivered := false
	for time.Now().Before(deadline) {
		if err := tr.AppendPCM([]byte{1, 2, 3}); err != nil {
			t.Fatalf("AppendPCM after ready: %v", err)
		}
		select {
		case b := <-gotBinary:
			if bytes.Equal(b, []byte{1, 2, 3}) {
				delivered = true
			}
		case <-time.After(10 * time.Millisecond):
		}
		if delivered {
			break
		}
	}
	if !delivered {
		t.Fatal("server did not receive PCM frame after ready within 2s")
	}

	// Concurrent AppendPCM and Stop must not race or panic under -race.
	var wg sync.WaitGroup
	wg.Add(2)
	go func() {
		defer wg.Done()
		for range 50 {
			_ = tr.AppendPCM([]byte{4, 5, 6})
		}
	}()
	go func() {
		defer wg.Done()
		_ = tr.Stop()
		_ = tr.Stop() // idempotent second Stop
	}()
	wg.Wait()
}

func TestWhisperConcurrentAppendStopRace(t *testing.T) {
	tr, err := NewWhisper(func(pcm []byte) (string, error) {
		return "ok", nil
	}, func(string) {})
	if err != nil {
		t.Fatalf("NewWhisper: %v", err)
	}

	var wg sync.WaitGroup
	wg.Add(2)
	go func() {
		defer wg.Done()
		for range 50 {
			_ = tr.AppendPCM([]byte{1, 2, 3, 4})
		}
	}()
	go func() {
		defer wg.Done()
		_ = tr.Stop()
		_ = tr.Stop()
	}()
	wg.Wait()
}
