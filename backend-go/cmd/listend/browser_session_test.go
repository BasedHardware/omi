package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/gorilla/websocket"
	"golang.org/x/time/rate"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenlive"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type recordedLeg struct {
	Close  int    `json:"close"`
	Prefix string `json:"prefix"`
	Path   string `json:"path"`
	Wire   []any  `json:"wire"`
}
type browserSession struct {
	Frames []any         `json:"frames"`
	Reply  string        `json:"reply"`
	Legs   []recordedLeg `json:"legs"`
	Start  int           `json:"start"`
	End    int           `json:"end"`
	Closed []any         `json:"closed"`
	Error  int           `json:"error"`
}
type liveCase struct {
	Preference string   `json:"preference"`
	Timeout    string   `json:"timeout"`
	Vocabulary []string `json:"vocabulary"`
	Device     any      `json:"device"`
	Prelude    []string `json:"prelude"`
	Language   string   `json:"language"`
	Platform   string   `json:"platform"`
	Mode       string   `json:"mode"`
	Control    string   `json:"control"`
	Reason     string   `json:"reason"`
	Example    int      `json:"example"`
}

func TestLiveTimeouts(t *testing.T)    { testBrowserTraces(t, "timeouts", 9) }
func TestParakeetDrop(t *testing.T)    { testBrowserTraces(t, "dropped", 1) }
func TestParakeetSession(t *testing.T) { testBrowserTraces(t, "parakeet", 9) }
func TestWebDevice(t *testing.T)       { testBrowserTraces(t, "devices", 8) }
func TestReopen(t *testing.T)          { testBrowserTraces(t, "reopen", 1) }
func TestImageChunks(t *testing.T)     { testBrowserTraces(t, "chunks", 16) }
func TestIdleSession(t *testing.T)     { testBrowserTraces(t, "idle", 1) }
func TestEmptySession(t *testing.T)    { testBrowserTraces(t, "empty", 1) }

func TestLiveLanguages(t *testing.T) { testBrowserTraces(t, "languages", 4) }

func TestSpeechResume(t *testing.T) { testBrowserTraces(t, "resume", 2) }

func TestMobileSession(t *testing.T) { testBrowserTraces(t, "mobile", 4) }

func TestBrowserSession(t *testing.T) { testBrowserTraces(t, "live", 35) }
func TestBrowserArchive(t *testing.T) { testBrowserTraces(t, "archive", 9) }

type recordedSessions struct {
	Path     string           `json:"path"`
	Cases    []liveCase       `json:"cases"`
	States   []any            `json:"states"`
	Examples []browserSession `json:"examples"`
	Common   map[string]any   `json:"common"`
	Fields   map[string]any   `json:"fields"`
}

func readSessions(t *testing.T, name string, count int) recordedSessions {
	t.Helper()
	var traces recordedSessions
	data, err := os.ReadFile("testdata/" + name + ".json")
	if err != nil || json.Unmarshal(data, &traces) != nil || len(traces.Cases) != count {
		t.Fatal("missing sessions", err)
	}
	for _, raw := range traces.States {
		state := liveValue[map[string]any](t, raw)
		maps.Copy(state, traces.Common)
		maps.Copy(liveValue[map[string]any](t, state["conversation"]), traces.Fields)
	}
	return traces
}

func testBrowserTraces(t *testing.T, name string, count int) {
	t.Helper()
	traces := readSessions(t, name, count)
	h := queuetest.Open(t, queuetest.Policy(), finalization.Declaration(finalizationdocs.Causes()...))
	for i, tc := range traces.Cases {
		if tc.Mode == "resume" {
			continue
		}
		t.Run(fmt.Sprint(i, tc.Mode), func(t *testing.T) {
			path, policy := traces.Path, "en"
			if tc.Preference != "" {
				path += "&stt_service=" + tc.Preference
			}
			if tc.Timeout != "" {
				path += "&conversation_timeout=" + tc.Timeout
			}
			if tc.Language != "" {
				policy = "multi"
				path = strings.Replace(path, "language=en", "language="+tc.Language, 1)
			}
			f := browserRig(t, h.Store, policy)
			if tc.Device != nil {
				start := liveValue[map[string]any](t, traces.States[traces.Examples[tc.Example].Start])
				if device, ok := liveValue[map[string]any](t, start["conversation"])["client_device_id"].(string); ok {
					f.localLive.device = device
				}
			}
			if tc.Platform != "" {
				path = strings.Replace(path, "/web/", "/", 1)
				f.localLive.device = tc.Platform + "_abcde012"
				f.header.Set("X-App-Platform", tc.Platform)
			}
			if name == "archive" {
				f.useArchive(t)
			}
			traces.Examples[tc.Example].play(t, f, path, tc, traces.States, endID)
			if i+1 < len(traces.Cases) && traces.Cases[i+1].Mode == "resume" {
				next := traces.Cases[i+1]
				first := f.read(t, f.conv)
				f.wallTime.delta.Add(int64(time.Second))
				traces.Examples[next.Example].play(t, f, path, next, traces.States, "223e4567-e89b-42d3-a456-426614174000")
				last := f.read(t, f.conv)
				for _, field := range []string{"started_at", "created_at", "home_display_version"} {
					sameTrace(t, last[field], first[field])
				}
			}
		})
	}
}

func browserRig(t *testing.T, q *queue.Store, language string) *replayRig {
	t.Helper()
	f := replayRigFor(t, language)
	l := f.localLive
	l.device = "web"
	l.released = new(atomic.Pointer[listenlive.BrowserRelease])
	l.budget = rate.NewLimiter(rate.Every(10*time.Second), 3)
	l.receipts = redistest.Open(t, os.Getenv)
	l.quiet = &finalization.Service{Queue: q, Quiet: finalizationdocs.Store{Docs: f.Store, Clock: f.wall}}
	l.binding.Recording = l.binding.Conversation
	f.session = f.user + "/recording_sessions/" + l.binding.Recording
	if _, err := f.Raw.Doc(f.conv).Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	f.set(t, f.user, map[string]any{"uid": l.binding.Owner, "private_cloud_sync_enabled": false, "data_protection_level": "enhanced",
		"transcription_preferences": map[string]any{"single_language_mode": true}, "subscription": map[string]any{"plan": "unlimited_v2", "status": "active", "current_period_end": 2000000000}})
	return f
}

func liveValue[T any](t *testing.T, v any) T {
	t.Helper()
	value, ok := v.(T)
	if !ok {
		t.Fatalf("invalid value %T (%v)", v, v)
	}
	return value
}

func liveJSON(t *testing.T, raw []byte) any {
	t.Helper()
	var value any
	if err := json.Unmarshal(raw, &value); err != nil {
		t.Fatal(err)
	}
	return value
}

func (f *replayRig) prepareCase(t *testing.T, mode string, tc browserSession) {
	t.Helper()
	f.wallTime.watch = make(chan time.Time, 1)
	switch mode {
	case "idle", "reopen":
		f.wallTime.pending = make(chan time.Time, 1)
		f.wallTime.retire = make(chan time.Time, 1)
	case "empty":
		f.wallTime.initial = make(chan time.Time, 1)
	case "basic", "plus":
		data := f.read(t, f.user)
		liveValue[map[string]any](t, data["subscription"])["plan"] = mode
		f.set(t, f.user, data)
		now := f.wall.Now().UTC()
		id := now.Format("2006-01") + "-01-00"
		seconds := 18000
		if mode == "plus" {
			seconds = 90000
		}
		f.set(t, f.user+"/hourly_usage/"+id, map[string]any{"id": id, "year": now.Year(), "month": int(now.Month()), "transcription_seconds": seconds})
	case "switch", "velma", "recover", "parakeet", "cooldown", "dropped", "choice":
		parakeet := mode == "choice" || mode == "parakeet" || mode == "dropped"
		idx := 0
		if mode == "switch" {
			idx = 1
		}
		peer := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			f.providers.Add(1)
			defer f.providers.Done()
			if r.RequestURI != tc.Legs[idx].Path || r.Header.Get("Authorization") != "" {
				t.Error("replacement request")
			}
			p, err := upgrade(w, r, "")
			if err != nil {
				t.Error(err)
				return
			}
			if parakeet {
				if err = p.WriteMessage(websocket.TextMessage, []byte(`{"type":"ready"}`)); err != nil {
					t.Error(err)
				}
			}
			f.mock <- p
		}))
		t.Cleanup(peer.Close)
		addr := netip.MustParseAddrPort(peer.Listener.Addr().String())
		if parakeet {
			slot := 0
			switch mode {
			case "dropped":
				f.localLive.peers[1] = f.localLive.peers[0]
			case "choice":
				slot = 1
			}
			f.localLive.peers[slot] = replayPeer{"parakeet", addr}
			return
		}
		f.localLive.peers[1-idx] = f.localLive.peers[0]
		f.localLive.peers[idx] = replayPeer{"modulate", addr}
	}
}

func (f *replayRig) nextLeg(t *testing.T, leg recordedLeg) *websocket.Conn {
	t.Helper()
	select {
	case p := <-f.mock:
		t.Cleanup(func() { closeQuietly(p) })
		if leg.Wire[0] != "ready" {
			sameTrace(t, liveJSON(t, readReplay(t, p, websocket.TextMessage)), leg.Wire[0])
		}
		return p
	case <-time.After(4 * time.Second):
		t.Fatal("missing peer")
	}
	return nil
}

func (f *replayRig) startSession(t *testing.T, path string, frames []any, device any) (*websocket.Conn, []any) {
	t.Helper()
	var headers http.Header
	if !strings.HasPrefix(f.localLive.device, "web") {
		headers = f.header
	}
	c := dialRelay(t, f.url+path, headers)
	t.Cleanup(func() { closeQuietly(c) })
	if headers == nil {
		auth := map[string]any{"type": "auth", "token": bearer(f.header.Get("Authorization"))}
		if device != nil {
			auth["device_id_hash"], auth["platform"] = device, "android"
		}
		if err := c.WriteJSON(auth); err != nil {
			t.Fatal(err)
		}
	}
	for i, want := range frames {
		raw := readReplay(t, c, websocket.TextMessage)
		if want == "ping" {
			sameTrace(t, string(raw), want)
			continue
		}
		frame := liveJSON(t, raw)
		sameTrace(t, frame, want)
		if liveValue[map[string]any](t, frame)["status"] == "ready" {
			return c, frames[i+1:]
		}
	}
	t.Fatal("missing ready")
	return nil, nil
}

func (tc browserSession) play(t *testing.T, f *replayRig, path string, scenario liveCase, states []any, receiptID string) {
	t.Helper()
	if scenario.Vocabulary != nil {
		data := f.read(t, f.user)
		liveValue[map[string]any](t, data["transcription_preferences"])["vocabulary"] = scenario.Vocabulary
		f.set(t, f.user, data)
	}
	f.prepareCase(t, scenario.Mode, tc)
	c, frames := f.startSession(t, path, tc.Frames, scenario.Device)
	p := f.nextLeg(t, tc.Legs[0])
	sameTrace(t, f.browserState(t, nil, "", receiptID, false), states[tc.Start])
	for _, msg := range scenario.Prelude {
		send(t, c, websocket.TextMessage, []byte(msg))
	}
	if scenario.Control != "" {
		send(t, c, websocket.TextMessage, []byte(scenario.Control))
	}
	if len(frames) > 0 {
		if event, ok := frames[0].(map[string]any); ok && event["status"] == "mobile_batch_admission" {
			sameTrace(t, liveJSON(t, readReplay(t, c, websocket.TextMessage)), event)
			frames = frames[1:]
		}
	}
	var line []any
	if scenario.Mode == "reopen" {
		pcm := bytes.Repeat([]byte{16, 0}, 16000)
		f.wallTime.delta.Add(int64(500 * time.Millisecond))
		send(t, c, websocket.BinaryMessage, pcm)
		sameTrace(t, readReplay(t, p, websocket.BinaryMessage), pcm)
		send(t, p, websocket.TextMessage, []byte(`{"tokens":[]}`))
		tc.retire(t, f, c, p, frames[0])
		frames = frames[1:]
		send(t, c, websocket.BinaryMessage, pcm)
		p = f.nextLeg(t, tc.Legs[1])
		sameTrace(t, readReplay(t, p, websocket.BinaryMessage), pcm)
		send(t, p, websocket.TextMessage, []byte(tc.Reply))
	} else if scenario.Mode != "image" && scenario.Mode != "empty" {
		p = tc.feed(t, f, c, p, scenario.Mode)
	}
	switch {
	case scenario.Mode == "idle" || scenario.Mode == "empty":
		tc.timeout(t, f, c, p, frames)
	case len(tc.Closed) > 0:
		tc.terminal(t, c, p, frames)
	default:
		line = tc.checkpoint(t, c, p, frames, receiptID)
	}
	f.sessions.Wait()
	if f.proxied.Load() != 0 {
		t.Fatal("relay")
	}
	sameTrace(t, f.browserState(t, line, scenario.Reason, receiptID, scenario.Mode == "reopen"), states[tc.End])
	if line != nil {
		sameTrace(t, line, frames[0])
	}
}

func (tc browserSession) feed(t *testing.T, f *replayRig, c, p *websocket.Conn, mode string) *websocket.Conn {
	t.Helper()
	pcm := bytes.Repeat([]byte{16, 0}, 16000)
	for i, leg := range tc.Legs {
		if i > 0 {
			switch {
			case tc.Legs[0].Close != 0:
				expectClosed(t, p, tc.Legs[0].Close)
			case len(tc.Legs[0].Wire) == 2:
				expectClosed(t, p, 1000)
			default:
				sameTrace(t, string(readReplay(t, p, websocket.TextMessage)), tc.Legs[0].Wire[2])
			}
			p = f.nextLeg(t, leg)
		}
		f.wallTime.delta.Add(int64(500 * time.Millisecond))
		send(t, c, websocket.BinaryMessage, pcm)
		if leg.Wire[1] != "pcm" || !bytes.Equal(readReplay(t, p, websocket.BinaryMessage), pcm) {
			t.Fatal("audio")
		}
		switch {
		case leg.Close != 0:
			send(t, p, websocket.CloseMessage, websocket.FormatCloseMessage(leg.Close, ""))
		case mode == "deletion":
			f.set(t, "account_deletions/"+f.localLive.binding.Owner, map[string]any{"wipe_status": "pending_deletion"})
			f.wallTime.watch <- f.wall.Now()
		case i == 0 && mode == "recover":
			send(t, p, websocket.TextMessage, []byte(`{"type":"error","error":"Internal server error"}`))
		case i == 0 && tc.Error != 0:
			if err := p.WriteJSON(map[string]any{"error_code": tc.Error}); err != nil {
				t.Fatal(err)
			}
		default:
			send(t, p, websocket.TextMessage, []byte(tc.Reply))
		}
	}
	return p
}

func (tc browserSession) terminal(t *testing.T, c, p *websocket.Conn, frames []any) {
	t.Helper()
	for _, event := range frames {
		sameTrace(t, liveJSON(t, readReplay(t, c, websocket.TextMessage)), event)
	}
	if len(tc.Legs[0].Wire) > 1 {
		sameTrace(t, string(readReplay(t, p, websocket.TextMessage)), tc.Legs[0].Wire[2])
	}
	tc.closedAs(t, c)
}

func (tc browserSession) timeout(t *testing.T, f *replayRig, c, p *websocket.Conn, frames []any) {
	t.Helper()
	if f.wallTime.initial != nil {
		sameTrace(t, len(frames), 0)
		sameTrace(t, len(tc.Legs[0].Wire), 1)
		f.wallTime.initial <- f.wall.Now()
		expectClosed(t, p, 1000)
	} else {
		for i, frame := range frames {
			if i == 0 {
				tc.retire(t, f, c, p, frame)
				continue
			}
			// Scheduling jitter can put the ninth or tenth ping just over 90 seconds.
			tick := time.Duration(i+1) * 10 * time.Second
			if i == len(frames)-1 && tick == 90*time.Second {
				tick += time.Second
			}
			f.wallTime.delta.Store(int64(tick))
			f.wallTime.tick <- f.wall.Now()
			sameTrace(t, string(readReplay(t, c, websocket.TextMessage)), frame)
		}
	}
	tc.closedAs(t, c)
}

func (tc browserSession) retire(t *testing.T, f *replayRig, c, p *websocket.Conn, frame any) {
	t.Helper()
	wire := tc.Legs[0].Wire
	f.wallTime.delta.Store(int64(7 * time.Second))
	f.wallTime.pending <- f.wall.Now()
	deadline := time.Now().Add(3 * time.Second)
	for !f.Exists(t, f.user+"/conversation_recovery_state/stale_in_progress") {
		if time.Now().After(deadline) {
			t.Fatal("missing recovery before first heartbeat")
		}
		time.Sleep(10 * time.Millisecond)
	}
	f.wallTime.delta.Add(int64(3500 * time.Millisecond))
	f.wallTime.tick <- f.wall.Now()
	sameTrace(t, string(readReplay(t, c, websocket.TextMessage)), frame)
	sameTrace(t, liveJSON(t, readReplay(t, p, websocket.TextMessage)), wire[2])
	f.wallTime.delta.Add(int64(4 * time.Second))
	f.wallTime.retire <- f.wall.Now()
	sameTrace(t, liveJSON(t, readReplay(t, p, websocket.TextMessage)), wire[3])
	send(t, p, websocket.TextMessage, []byte(`{"tokens":[{"text":"<fin>","is_final":true}]}`))
	sameTrace(t, string(readReplay(t, p, websocket.TextMessage)), wire[4])
	send(t, p, websocket.TextMessage, []byte(`{"finished":true}`))
}

func (tc browserSession) closedAs(t *testing.T, c *websocket.Conn) {
	t.Helper()
	_, _, err := c.ReadMessage()
	var end *websocket.CloseError
	if !errors.As(err, &end) {
		t.Fatal(err)
	}
	sameTrace(t, []any{end.Code, end.Text}, tc.Closed)
}

func (tc browserSession) checkpoint(t *testing.T, c, p *websocket.Conn, frames []any, receiptID string) []any {
	t.Helper()
	wire := tc.Legs[len(tc.Legs)-1].Wire
	var line []any
	if len(frames) == 2 {
		line = liveValue[[]any](t, liveJSON(t, readReplay(t, c, websocket.TextMessage)))
		sameTrace(t, len(line), len(liveValue[[]any](t, frames[0])))
	}
	if err := c.WriteJSON(map[string]any{"type": "end_checkpoint", "version": 1, "end_id": receiptID}); err != nil {
		t.Fatal(err)
	}
	if wire[0] == "ready" {
		sameTrace(t, string(readReplay(t, p, websocket.TextMessage)), wire[2])
		send(t, p, websocket.TextMessage, []byte(`{"type":"flushed"}`))
	} else if len(wire) >= 4 {
		sameTrace(t, liveJSON(t, readReplay(t, p, websocket.TextMessage)), wire[len(wire)-2])
		send(t, p, websocket.TextMessage, []byte(`{"tokens":[{"text":"<fin>","is_final":true}]}`))
	}
	sameTrace(t, liveJSON(t, readReplay(t, c, websocket.TextMessage)), frames[len(frames)-1])
	closeQuietly(c)
	sameTrace(t, string(readReplay(t, p, websocket.TextMessage)), wire[len(wire)-1])
	if wire[0] == "ready" {
		closeQuietly(p)
		return line
	}
	done := `{"finished":true}`
	if len(wire) == 3 {
		done = `{"type":"done"}`
	}
	send(t, p, websocket.TextMessage, []byte(done))
	expectClosed(t, p, 1000)
	return line
}
