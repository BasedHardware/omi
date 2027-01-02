package stt

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/gorilla/websocket"
)

type Engine string

const (
	Deepgram Engine = "deepgram"
	Whisper  Engine = "whisper"
	Parakeet Engine = "parakeet"
)

type Handler func(text string)

type StreamingTranscriber interface {
	AppendPCM(pcm []byte) error
	Stop() error
}

func ParakeetWSURL(apiURL string, sampleRate int) string {
	trimmed := strings.TrimSpace(apiURL)
	if trimmed == "" {
		return ""
	}
	raw := trimmed
	if strings.HasPrefix(trimmed, "//") {
		raw = "https:" + trimmed
	} else {
		schemeSep := strings.Index(trimmed, "://")
		if schemeSep < 0 || strings.ContainsAny(trimmed[:schemeSep], "/?#") {
			raw = "https://" + trimmed
		}
	}
	u, err := url.Parse(raw)
	if err != nil || u.Host == "" {
		return ""
	}
	switch strings.ToLower(u.Scheme) {
	case "http", "ws":
		u.Scheme = "ws"
	default:
		u.Scheme = "wss"
	}

	cleanPath := strings.TrimRight(u.Path, "/")
	u.Path = cleanPath + "/v3/stream"
	if u.RawPath != "" {
		u.RawPath = strings.TrimRight(u.RawPath, "/") + "/v3/stream"
	}

	var newParts []string
	foundSampleRate := false
	if u.RawQuery != "" {
		for _, part := range strings.Split(u.RawQuery, "&") {
			if part == "" {
				continue
			}
			k, _, _ := strings.Cut(part, "=")
			key, err := url.QueryUnescape(k)
			if err == nil && key == "sample_rate" {
				if !foundSampleRate {
					newParts = append(newParts, fmt.Sprintf("sample_rate=%d", sampleRate))
				}
				foundSampleRate = true
			} else {
				newParts = append(newParts, part)
			}
		}
	}
	if !foundSampleRate {
		newParts = append(newParts, fmt.Sprintf("sample_rate=%d", sampleRate))
	}
	u.RawQuery = strings.Join(newParts, "&")
	u.Fragment = ""
	return u.String()
}

// Engine-specific graceful-stop frames: Deepgram flushes and closes on a
// CloseStream JSON control message, Parakeet on a plain "finalize" text frame.
// Sending Parakeet's frame to Deepgram is ignored, so the socket would close
// with the server's final results never emitted.
var (
	deepgramFinalize = []byte(`{"type":"CloseStream"}`)
	parakeetFinalize = []byte("finalize")
)

// defaultDrainTimeout bounds how long Stop waits for the server's trailing
// results after the finalize frame before closing the socket.
const defaultDrainTimeout = 2 * time.Second

type wsTranscriber struct {
	conn      *websocket.Conn
	ready     atomic.Bool
	finalize  []byte
	done      chan struct{} // closed when the read loop returns
	readErr   error         // why the read loop returned; read only after done is closed
	drainWait time.Duration

	// writeMu serializes writes and Close: gorilla/websocket allows only one
	// concurrent writer. Stop never holds it while draining.
	writeMu sync.Mutex
	stopped bool  // Stop has begun; no audio may follow the finalize frame
	closed  bool  // conn.Close was called
	stopErr error // result of the Stop that closed conn
}

func (t *wsTranscriber) AppendPCM(pcm []byte) error {
	if t.conn == nil {
		return fmt.Errorf("not connected")
	}
	if !t.ready.Load() {
		return t.closedBeforeReady()
	}
	t.writeMu.Lock()
	defer t.writeMu.Unlock()
	if t.stopped {
		return fmt.Errorf("transcriber stopped")
	}
	return t.conn.WriteMessage(websocket.BinaryMessage, pcm)
}

// closedBeforeReady reports a stream the server closed before sending ready,
// e.g. Parakeet's 1013 capacity_full or service_not_ready. Such a stream never
// becomes ready, so treating it as still pending would drop every later chunk.
// It returns nil while the stream may still become ready.
func (t *wsTranscriber) closedBeforeReady() error {
	select {
	case <-t.done:
	default:
		return nil
	}
	// done closes after the read loop's last write to ready and readErr.
	if t.ready.Load() || t.readErr == nil {
		return nil
	}
	return fmt.Errorf("stream closed before ready: %w", t.readErr)
}

func (t *wsTranscriber) Stop() error {
	if t.conn == nil {
		return nil
	}
	t.beginStop()
	// Closing right after finalize drops the trailing results the server
	// emits in response; wait for the read loop to see the server close, or
	// for the bounded drain deadline, before tearing the socket down.
	wait := t.drainWait
	if wait <= 0 {
		wait = defaultDrainTimeout
	}
	select {
	case <-t.done:
	case <-time.After(wait):
	}
	t.writeMu.Lock()
	defer t.writeMu.Unlock()
	if t.closed {
		return t.stopErr
	}
	t.closed = true
	// Check before Close: closing also ends a read loop still awaiting ready.
	t.stopErr = t.closedBeforeReady()
	if err := t.conn.Close(); err != nil {
		t.stopErr = err
	}
	return t.stopErr
}

// beginStop refuses further audio and sends the finalize frame once.
func (t *wsTranscriber) beginStop() {
	t.writeMu.Lock()
	defer t.writeMu.Unlock()
	if t.stopped {
		return
	}
	t.stopped = true
	if t.finalize != nil {
		_ = t.conn.WriteMessage(websocket.TextMessage, t.finalize)
	}
}

func NewDeepgram(apiKey string, sampleRate int, onTranscript Handler) (StreamingTranscriber, error) {
	if apiKey == "" {
		return nil, fmt.Errorf("deepgram api key required")
	}
	if sampleRate == 0 {
		sampleRate = 16000
	}
	u := fmt.Sprintf(
		"wss://api.deepgram.com/v1/listen?punctuate=true&model=nova&language=en-US&encoding=linear16&sample_rate=%d&channels=1",
		sampleRate,
	)
	h := http.Header{}
	h.Set("Authorization", "Token "+apiKey)
	conn, _, err := websocket.DefaultDialer.Dial(u, h)
	if err != nil {
		return nil, err
	}
	t := &wsTranscriber{conn: conn, finalize: deepgramFinalize, done: make(chan struct{})}
	t.ready.Store(true)
	go func() {
		defer close(t.done)
		readDeepgram(conn, onTranscript)
	}()
	return t, nil
}

func readDeepgram(conn *websocket.Conn, onTranscript Handler) {
	for {
		_, data, err := conn.ReadMessage()
		if err != nil {
			return
		}
		var msg map[string]any
		if json.Unmarshal(data, &msg) != nil {
			continue
		}
		channel, _ := msg["channel"].(map[string]any)
		alts, _ := channel["alternatives"].([]any)
		if len(alts) == 0 {
			continue
		}
		alt, _ := alts[0].(map[string]any)
		text, _ := alt["transcript"].(string)
		if text != "" && onTranscript != nil {
			onTranscript(text)
		}
	}
}

func NewParakeet(apiURL string, sampleRate int, onTranscript Handler) (StreamingTranscriber, error) {
	if apiURL == "" {
		return nil, fmt.Errorf("parakeet api url required")
	}
	if sampleRate == 0 {
		sampleRate = 16000
	}
	u := ParakeetWSURL(apiURL, sampleRate)
	if _, err := url.Parse(u); err != nil {
		return nil, err
	}
	conn, _, err := websocket.DefaultDialer.Dial(u, nil)
	if err != nil {
		return nil, err
	}
	t := &wsTranscriber{conn: conn, finalize: parakeetFinalize, done: make(chan struct{})}
	// wait ready in background and stream
	go func() {
		defer close(t.done)
		for {
			_, data, err := conn.ReadMessage()
			if err != nil {
				t.readErr = err
				return
			}
			var msg map[string]any
			if json.Unmarshal(data, &msg) != nil {
				continue
			}
			if msg["type"] == "ready" {
				t.ready.Store(true)
				continue
			}
			if text := extractText(msg); text != "" && onTranscript != nil {
				onTranscript(text)
			}
		}
	}()
	return t, nil
}

func extractText(msg map[string]any) string {
	if t, ok := msg["text"].(string); ok && t != "" {
		return t
	}
	if t, ok := msg["transcript"].(string); ok && t != "" {
		return t
	}
	return ""
}

// NewWhisper is feature-gated: requires injected runner.
// If the runner fails during Stop, call Stop again to retry the buffered
// audio. The transcriber no longer accepts new audio once Stop is called.
func NewWhisper(runner func(pcm []byte) (string, error), onTranscript Handler) (StreamingTranscriber, error) {
	if runner == nil {
		return nil, fmt.Errorf("whisper runner required (build without local model by default)")
	}
	return &whisperBatch{runner: runner, onTranscript: onTranscript, batch: 16000 * 2 * 5}, nil
}

type whisperBatch struct {
	runner       func(pcm []byte) (string, error)
	onTranscript Handler
	batch        int

	mu         sync.Mutex // guards the fields below; held while runner runs, never during onTranscript
	buf        []byte
	stopped    bool
	pending    []string // transcripts awaiting delivery, oldest first
	delivering bool     // one caller at a time drains pending, keeping order
}

func (w *whisperBatch) AppendPCM(pcm []byte) error {
	if err := w.appendAndRun(pcm); err != nil {
		return err
	}
	w.deliver()
	return nil
}

func (w *whisperBatch) appendAndRun(pcm []byte) error {
	w.mu.Lock()
	defer w.mu.Unlock()
	// Audio that arrives after Stop belongs to no session. Buffering it would
	// run the model and deliver transcripts after Stop had returned.
	if w.stopped {
		return fmt.Errorf("whisper transcriber stopped")
	}
	w.buf = append(w.buf, pcm...)
	if len(w.buf) < w.batch {
		return nil
	}
	return w.runLocked()
}

func (w *whisperBatch) Stop() error {
	if err := w.stopAndRun(); err != nil {
		return err
	}
	w.deliver()
	return nil
}

func (w *whisperBatch) stopAndRun() error {
	w.mu.Lock()
	defer w.mu.Unlock()
	w.stopped = true
	if len(w.buf) == 0 {
		return nil
	}
	return w.runLocked()
}

// runLocked transcribes the whole buffer. On error the buffered audio is kept
// so the next call retries the same samples instead of silently dropping them.
func (w *whisperBatch) runLocked() error {
	text, err := w.runner(w.buf)
	if err != nil {
		return err
	}
	w.buf = nil
	if text != "" && w.onTranscript != nil {
		w.pending = append(w.pending, text)
	}
	return nil
}

// deliver hands pending transcripts to onTranscript in order, without holding
// mu, so the handler may itself call AppendPCM or Stop.
func (w *whisperBatch) deliver() {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.delivering {
		return
	}
	w.delivering = true
	defer func() { w.delivering = false }()
	for len(w.pending) > 0 {
		text := w.pending[0]
		w.pending = w.pending[1:]
		func() {
			w.mu.Unlock()
			defer w.mu.Lock()
			w.onTranscript(text)
		}()
	}
}
