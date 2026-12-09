package main

import (
	"context"
	"encoding/binary"
	"errors"
	"io"
	"log/slog"
	"math"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/coder/websocket"
	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// recorder is a sink for every port that records calls and can block until released.
type recorder struct {
	mu          sync.Mutex
	settings    pushd.Settings
	settingsErr error
	transcripts map[string][]pushd.TranscriptItem
	audio       []pushd.AudioItem
	finalized   []pushd.Process
	learned     []pushd.SpeakerItem
	block       chan struct{} // when non-nil, audio and finalization wait for it to close
	reply       []byte
}

func newRecorder(settings pushd.Settings) *recorder {
	return &recorder{settings: settings, transcripts: map[string][]pushd.TranscriptItem{}}
}

type named struct {
	*recorder
	name string
}

func (r named) Transcript(_ context.Context, _, _ string, item pushd.TranscriptItem) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.transcripts[r.name] = append(r.transcripts[r.name], item)
	return nil
}

func (r *recorder) Settings(context.Context, string) (pushd.Settings, error) {
	return r.settings, r.settingsErr
}

func (r *recorder) Audio(ctx context.Context, _ string, item pushd.AudioItem) error {
	if r.block != nil {
		select {
		case <-r.block:
		case <-ctx.Done():
			return ctx.Err()
		}
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	r.audio = append(r.audio, item)
	return nil
}

func (r *recorder) Finalize(ctx context.Context, _, _ string, p pushd.Process, reply func([]byte)) error {
	if r.block != nil {
		select {
		case <-r.block:
		case <-ctx.Done():
			return ctx.Err()
		}
	}
	r.mu.Lock()
	r.finalized = append(r.finalized, p)
	out := r.reply
	r.mu.Unlock()
	if out != nil {
		reply(out)
	}
	return nil
}

func (r *recorder) Learn(_ context.Context, _ string, _ int, item pushd.SpeakerItem) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.learned = append(r.learned, item)
	return nil
}

func (r *recorder) sinks() sinks {
	return sinks{
		settings: r,
		transcripts: map[string]transcriptSink{
			sinkIntegrations: named{r, sinkIntegrations}, sinkTranscriptWebhook: named{r, sinkTranscriptWebhook},
		},
		audio:     map[pushd.AudioKind]audioSink{pushd.AudioApp: r, pushd.AudioWebhook: r},
		finalizer: r,
		speaker:   r,
	}
}

func (r *recorder) snapshot() (map[string]int, int, int, int) {
	r.mu.Lock()
	defer r.mu.Unlock()
	counts := map[string]int{}
	for name, items := range r.transcripts {
		counts[name] = len(items)
	}
	return counts, len(r.audio), len(r.finalized), len(r.learned)
}

// ioTimeout bounds one client step. It only catches hangs, so it is generous: CI and shared
// build hosts run these tests under heavy load and the race detector.
const ioTimeout = 30 * time.Second

func testConfig() config {
	return config{
		mode: modeShadow, maxSessions: 1000, maxFrameBytes: 4 << 20, receiveTimeout: time.Minute,
		drainTimeout: 2 * time.Second, finalizeTimeout: 2 * time.Second,
	}
}

type harness struct {
	srv    *server
	http   *httptest.Server
	cancel context.CancelFunc
	m      *metrics
}

func startHarness(t *testing.T, cfg config, s sinks) *harness {
	t.Helper()
	lifetime, cancel := context.WithCancel(context.Background())
	m := newMetrics()
	srv := newServer(cfg, s, m, slog.New(slog.NewTextHandler(io.Discard, nil)))
	h := &harness{srv: srv, http: httptest.NewServer(srv.routes(lifetime)), cancel: cancel, m: m}
	t.Cleanup(func() {
		h.http.CloseClientConnections()
		h.http.Close()
		cancel()
	})
	return h
}

func (h *harness) dial(t *testing.T, query string) *websocket.Conn {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), ioTimeout)
	defer cancel()
	url := "ws" + strings.TrimPrefix(h.http.URL, "http") + "/v1/trigger/listen?" + query
	ws, resp, err := websocket.Dial(ctx, url, nil)
	closeBody(t, resp)
	if err != nil {
		t.Fatalf("dial: %v", err)
	}
	ws.SetReadLimit(1 << 20)
	return ws
}

func send(t *testing.T, ws *websocket.Conn, frame []byte) {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), ioTimeout)
	defer cancel()
	if err := ws.Write(ctx, websocket.MessageBinary, frame); err != nil {
		t.Fatalf("write: %v", err)
	}
}

// readUntilClose returns the frames received before the close and the close code.
func readUntilClose(t *testing.T, ws *websocket.Conn) ([][]byte, websocket.StatusCode) {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 2*ioTimeout)
	defer cancel()
	var frames [][]byte
	for {
		_, data, err := ws.Read(ctx)
		if err != nil {
			if errors.Is(err, context.DeadlineExceeded) {
				t.Fatal("socket did not close")
			}
			return frames, websocket.CloseStatus(err)
		}
		frames = append(frames, data)
	}
}

func readOne(t *testing.T, ws *websocket.Conn) []byte {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), ioTimeout)
	defer cancel()
	_, data, err := ws.Read(ctx)
	if err != nil {
		t.Fatalf("read: %v", err)
	}
	return data
}

func frameOf(op pushd.Opcode, body string) []byte {
	out := make([]byte, 4, 4+len(body))
	binary.LittleEndian.PutUint32(out, uint32(op))
	return append(out, body...)
}

func audioFrame(start float64, pcm []byte) []byte {
	out := make([]byte, 12, 12+len(pcm))
	binary.LittleEndian.PutUint32(out, uint32(pushd.OpAudio))
	binary.LittleEndian.PutUint64(out[4:], math.Float64bits(start))
	return append(out, pcm...)
}

func eventually(t *testing.T, what string, ok func() bool) {
	t.Helper()
	deadline := time.Now().Add(2 * ioTimeout)
	for !ok() {
		if time.Now().After(deadline) {
			t.Fatalf("timed out waiting for %s", what)
		}
		time.Sleep(10 * time.Millisecond)
	}
}

func sessionCount(m *metrics, outcome, reason string) float64 {
	return value(m.sessions.WithLabelValues(outcome, reason))
}

// value reads one counter or gauge without pulling in prometheus/testutil.
func value(c prometheus.Metric) float64 {
	var m dto.Metric
	if err := c.Write(&m); err != nil {
		return -1
	}
	if m.Counter != nil {
		return m.Counter.GetValue()
	}
	return m.Gauge.GetValue()
}

func closeBody(t *testing.T, resp *http.Response) {
	t.Helper()
	if resp == nil || resp.Body == nil {
		return
	}
	if err := resp.Body.Close(); err != nil {
		t.Logf("close body: %v", err)
	}
}

// hang up ends a test socket; a failed close handshake is not what these tests check.
func hangUp(t *testing.T, ws *websocket.Conn) {
	t.Helper()
	if err := ws.Close(websocket.StatusNormalClosure, ""); err != nil {
		t.Logf("close: %v", err)
	}
}

func (h *harness) get(t *testing.T, path string) int {
	t.Helper()
	return h.do(t, http.MethodGet, path)
}

func (h *harness) do(t *testing.T, method, path string) int {
	t.Helper()
	req, err := http.NewRequestWithContext(context.Background(), method, h.http.URL+path, nil)
	if err != nil {
		t.Fatal(err)
	}
	resp, err := h.http.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	closeBody(t, resp)
	return resp.StatusCode
}
