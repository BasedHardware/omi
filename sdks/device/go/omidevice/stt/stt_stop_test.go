package stt

import (
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/gorilla/websocket"
)

var upgrader = websocket.Upgrader{CheckOrigin: func(*http.Request) bool { return true }}

// dialTestServer upgrades an in-process HTTP handler to a websocket and
// returns the client conn plus the server's view of the connection.
func dialTestServer(t *testing.T, serve func(*websocket.Conn)) (*websocket.Conn, func()) {
	t.Helper()
	serverReady := make(chan struct{})
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		c, err := upgrader.Upgrade(w, r, nil)
		if err != nil {
			return
		}
		close(serverReady)
		serve(c)
	}))
	conn, _, err := websocket.DefaultDialer.Dial("ws"+strings.TrimPrefix(srv.URL, "http"), nil)
	if err != nil {
		srv.Close()
		t.Fatalf("dial: %v", err)
	}
	<-serverReady
	return conn, srv.Close
}

func TestStopSendsCloseStreamForDeepgram(t *testing.T) {
	gotFrame := make(chan string, 1)
	conn, closeSrv := dialTestServer(t, func(c *websocket.Conn) {
		defer c.Close()
		_, data, err := c.ReadMessage()
		if err != nil {
			return
		}
		gotFrame <- string(data)
	})
	defer closeSrv()

	tr := &wsTranscriber{conn: conn, finalize: deepgramFinalize, done: make(chan struct{})}
	go func() {
		defer close(tr.done)
		readDeepgram(conn, nil)
	}()

	if err := tr.Stop(); err != nil {
		t.Fatalf("Stop: %v", err)
	}
	select {
	case frame := <-gotFrame:
		if frame != `{"type":"CloseStream"}` {
			t.Fatalf("finalize frame = %q, want CloseStream JSON", frame)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("server never received a finalize frame")
	}
}

func TestStopDrainsTrailingResultsBeforeClose(t *testing.T) {
	conn, closeSrv := dialTestServer(t, func(c *websocket.Conn) {
		defer c.Close()
		// Read the finalize frame, emit a trailing result, then close —
		// the real Deepgram behavior after CloseStream.
		if _, _, err := c.ReadMessage(); err != nil {
			return
		}
		_ = c.WriteMessage(websocket.TextMessage,
			[]byte(`{"channel":{"alternatives":[{"transcript":"final words"}]}}`))
	})
	defer closeSrv()

	tr := &wsTranscriber{conn: conn, finalize: parakeetFinalize, done: make(chan struct{})}
	var mu sync.Mutex
	var got []string
	go func() {
		defer close(tr.done)
		readDeepgram(conn, func(text string) {
			mu.Lock()
			got = append(got, text)
			mu.Unlock()
		})
	}()

	if err := tr.Stop(); err != nil {
		t.Fatalf("Stop: %v", err)
	}
	mu.Lock()
	defer mu.Unlock()
	if len(got) != 1 || got[0] != "final words" {
		t.Fatalf("drained transcripts = %v, want [final words]", got)
	}
}

func TestStopReturnsAfterDrainDeadlineWhenServerStaysOpen(t *testing.T) {
	release := make(chan struct{})
	conn, closeSrv := dialTestServer(t, func(c *websocket.Conn) {
		_, _, _ = c.ReadMessage()
		<-release // hold the socket open past the drain deadline
	})
	defer closeSrv()
	defer close(release)

	tr := &wsTranscriber{
		conn:      conn,
		finalize:  parakeetFinalize,
		done:      make(chan struct{}), // never closed: no read loop running
		drainWait: 50 * time.Millisecond,
	}
	start := time.Now()
	if err := tr.Stop(); err != nil {
		t.Fatalf("Stop: %v", err)
	}
	if elapsed := time.Since(start); elapsed > time.Second {
		t.Fatalf("Stop blocked %v past the drain deadline", elapsed)
	}
}

func TestWhisperRetainsBufferOnRunnerError(t *testing.T) {
	fail := errors.New("runner down")
	calls := 0
	w := &whisperBatch{
		batch: 4,
		runner: func(pcm []byte) (string, error) {
			calls++
			if calls == 1 {
				return "", fail
			}
			return "ok", nil
		},
	}
	if err := w.AppendPCM([]byte{1, 2, 3, 4}); !errors.Is(err, fail) {
		t.Fatalf("first AppendPCM error = %v, want runner failure", err)
	}
	if len(w.buf) != 4 {
		t.Fatalf("buffer after failed run = %d bytes, want the 4 retained", len(w.buf))
	}
	// The retained bytes plus new audio are retried together on the next call.
	if err := w.AppendPCM([]byte{5, 6, 7, 8}); err != nil {
		t.Fatalf("retry AppendPCM: %v", err)
	}
	if calls != 2 {
		t.Fatalf("runner calls = %d, want 2 (first batch retried)", calls)
	}
}

func TestWhisperRefusesAudioAfterStop(t *testing.T) {
	calls := 0
	var got []string
	w := &whisperBatch{
		batch: 4,
		runner: func(pcm []byte) (string, error) {
			calls++
			return "hello", nil
		},
		onTranscript: func(text string) { got = append(got, text) },
	}
	if err := w.AppendPCM([]byte{1, 2}); err != nil {
		t.Fatalf("AppendPCM before Stop: %v", err)
	}
	if err := w.Stop(); err != nil {
		t.Fatalf("Stop: %v", err)
	}
	if calls != 1 || len(got) != 1 {
		t.Fatalf("Stop flush: runner calls = %d, transcripts = %v, want 1 and [hello]", calls, got)
	}
	// A full batch after Stop must not be buffered, transcribed or delivered,
	// and a repeated Stop has nothing left to flush.
	if err := w.AppendPCM([]byte{3, 4, 5, 6}); err == nil {
		t.Fatal("AppendPCM after Stop returned nil, want an error")
	}
	if err := w.Stop(); err != nil {
		t.Fatalf("second Stop: %v", err)
	}
	if calls != 1 || len(got) != 1 {
		t.Fatalf("after Stop: runner calls = %d, transcripts = %v, want only the audio accepted before Stop", calls, got)
	}
}

func TestWhisperStopRetriesOnlyThePendingTail(t *testing.T) {
	failure := errors.New("runner temporarily unavailable")
	var batches, transcripts []string
	tr, err := NewWhisper(func(pcm []byte) (string, error) {
		batches = append(batches, string(pcm))
		if len(batches) <= 2 {
			return "", failure
		}
		return "final words", nil
	}, func(text string) { transcripts = append(transcripts, text) })
	if err != nil {
		t.Fatal(err)
	}

	if err := tr.AppendPCM([]byte("tail")); err != nil {
		t.Fatal(err)
	}
	for attempt := 1; attempt <= 2; attempt++ {
		if err := tr.Stop(); !errors.Is(err, failure) {
			t.Fatalf("Stop attempt %d = %v, want runner failure", attempt, err)
		}
		if err := tr.AppendPCM([]byte("late")); err == nil {
			t.Fatal("accepted new audio after Stop")
		}
	}
	if err := tr.Stop(); err != nil {
		t.Fatalf("retry after recovery: %v", err)
	}
	if err := tr.Stop(); err != nil {
		t.Fatalf("Stop after successful retry: %v", err)
	}
	if !slices.Equal(batches, []string{"tail", "tail", "tail"}) {
		t.Fatalf("runner received %q, want the same tail three times", batches)
	}
	if !slices.Equal(transcripts, []string{"final words"}) {
		t.Fatalf("transcripts = %q, want one final result", transcripts)
	}
}
