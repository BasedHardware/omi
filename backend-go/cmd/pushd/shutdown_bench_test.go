package main

import (
	"bytes"
	"context"
	"fmt"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/coder/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Run once with -bench PodShutdown -benchtime=1x -timeout=12m.
func BenchmarkPodShutdown(b *testing.B) {
	if testing.Short() {
		b.Skip("six minutes of real socket traffic")
	}
	cfg, err := readConfig(env(map[string]string{"PUSHD_SHUTDOWN_GRACE": "10s"}))
	if err != nil {
		b.Fatal(err)
	}
	checkPreStopSlots(b, cfg)
	h, audio, sockets := shutdownPeers(b, cfg, 5)
	start := time.Now()
	for round := range 7 {
		time.Sleep(time.Until(start.Add(time.Duration(round) * time.Minute)))
		audio.sendRound(b, sockets, round, 32000)
	}
	hook := time.Now()
	done := make(chan error, 1)
	go func() { done <- requestDrain(b.Context(), strings.TrimPrefix(h.http.URL, "http://")) }()
	eventually(b, "preStop started", h.srv.draining.Load)
	// Send through deregistration, then leave a partial batch outstanding
	// on each socket so the silent SIGTERM fallback has to flush it.
	audio.sendRound(b, sockets, 7, 32000)
	time.Sleep(deregister / 2)
	audio.sendRound(b, sockets, 8, 32000)
	audio.sendRound(b, sockets, 9, 16000)
	audio.accepted(b, h)
	if err = <-done; err != nil {
		b.Fatal(err)
	}
	if h.srv.sessions() != len(sockets) || h.srv.remaining(true) != len(sockets) || time.Since(hook) < deregister+ackWait {
		b.Fatal("preStop ended early")
	}
	b.Logf("traffic %v, preStop %v", hook.Sub(start), time.Since(hook))
	checkRestartSlots(b, h, sockets)
	audio.verify(b)
}

// Exercise the same scheduler with known draws on live sockets. Map iteration
// assigns peers randomly, so check the ordered offsets and identify the peer
// by its restart flag before sending its last frame.
func checkPreStopSlots(b *testing.B, cfg config) {
	b.Helper()
	cfg.jitter = 6 * time.Second
	h, audio, sockets := shutdownPeers(b, cfg, 3)
	h.srv.mu.Lock()
	conns := make(map[string]*connection)
	for c := range h.srv.conns {
		conns[c.params.UID] = c
	}
	h.srv.mu.Unlock()
	h.srv.beginDrain()
	done := make(chan struct{})
	start := time.Now()
	go func() {
		defer close(done)
		draws := []float64{0.75, 0.25, 0.5}
		h.srv.trickle(b.Context(), func() float64 {
			draw := draws[0]
			draws = draws[1:]
			return draw
		})
	}()
	audio.sendRound(b, sockets, 0, 32000)
	for slot := range sockets {
		want := deregister + time.Duration(slot+1)*cfg.jitter/4
		var i int
		eventually(b, "preStop restart flag", func() bool {
			for j := range sockets {
				if c := conns[peerID(j)]; c != nil && c.restart.Load() {
					i = j
					return true
				}
			}
			return false
		})
		elapsed := time.Since(start)
		if elapsed < want || elapsed > want+time.Second {
			b.Fatalf("peer %d flagged at %v, want %v to %v", i, elapsed, want, want+time.Second)
		}
		delete(conns, peerID(i))
		audio.sendBatch(b, sockets[i], i, 1, 16000)
		checkPreStopClose(b, sockets[i])
		b.Logf("peer %d flagged at %v, closed 1012 after final audio", i, elapsed)
	}
	<-done
	eventually(b, "preStop sockets drained", func() bool { return h.srv.sessions() == 0 })
	audio.accepted(b, h)
	audio.verify(b)
}

func checkPreStopClose(b *testing.B, ws *websocket.Conn) {
	b.Helper()
	ctx, cancel := context.WithTimeout(b.Context(), ioTimeout)
	defer cancel()
	_, _, err := ws.Read(ctx)
	if websocket.CloseStatus(err) != websocket.StatusServiceRestart {
		b.Fatalf("expected preStop 1012, got %v", err)
	}
}

type shutdownAudio struct {
	mu   sync.Mutex
	got  map[string][]string
	want map[string][]string
	sent int
}

func (a *shutdownAudio) Audio(_ context.Context, uid string, item pushd.AudioItem) error {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.got[uid] = append(a.got[uid], string(item.Data))
	return nil
}

func peerID(i int) string { return fmt.Sprintf("peer%d", i) }

func shutdownPeers(b *testing.B, cfg config, peers int) (*harness, *shutdownAudio, []*websocket.Conn) {
	b.Helper()
	one := 1
	s := newRecorder(pushd.Settings{WebhookSeconds: &one}).sinks()
	audio := &shutdownAudio{got: make(map[string][]string), want: make(map[string][]string)}
	s.audio[pushd.AudioWebhook] = audio
	h := startHarness(b, cfg, s)
	sockets := make([]*websocket.Conn, peers)
	for i := range sockets {
		ws := h.dial(b, "uid="+peerID(i)+"&sample_rate=16000")
		b.Cleanup(func() { h.srv.closeNow(ws) })
		sockets[i] = ws
	}
	eventually(b, "all admitted", func() bool { return h.srv.sessions() == peers })
	return h, audio, sockets
}

func (a *shutdownAudio) sendRound(b *testing.B, sockets []*websocket.Conn, round, size int) {
	b.Helper()
	for i, ws := range sockets {
		a.sendBatch(b, ws, i, round, size)
	}
}

func (a *shutdownAudio) sendBatch(b *testing.B, ws *websocket.Conn, i, round, size int) {
	b.Helper()
	pcm := bytes.Repeat([]byte{byte(i), byte(round)}, size/2)
	send(b, ws, audioFrame(float64(round), pcm))
	uid := peerID(i)
	a.want[uid] = append(a.want[uid], string(pcm))
	a.sent++
}

func (a *shutdownAudio) accepted(b *testing.B, h *harness) {
	b.Helper()
	eventually(b, "all audio received", func() bool { return value(h.m.frames.WithLabelValues("101")) == float64(a.sent) })
}

func (a *shutdownAudio) verify(b *testing.B) {
	b.Helper()
	a.mu.Lock()
	defer a.mu.Unlock()
	if len(a.got) != len(a.want) {
		b.Fatalf("audio for %d peers, want %d", len(a.got), len(a.want))
	}
	for uid, want := range a.want {
		if got := a.got[uid]; !slices.Equal(got, want) {
			b.Fatalf("%s audio differs: got %d batches, want %d in order", uid, len(got), len(want))
		}
	}
	b.Logf("%d batches delivered exactly once in peer order", a.sent)
}

func checkRestartSlots(b *testing.B, h *harness, sockets []*websocket.Conn) {
	b.Helper()
	type result struct {
		at   time.Time
		code websocket.StatusCode
	}
	closed := make(chan result, len(sockets))
	ctx, cancel := context.WithTimeout(b.Context(), ioTimeout)
	defer cancel()
	for _, ws := range sockets {
		go func() {
			_, _, err := ws.Read(ctx)
			closed <- result{time.Now(), websocket.CloseStatus(err)}
		}()
	}
	signal, stop := context.WithCancel(b.Context())
	start := time.Now()
	stop()
	if err := serveUntil(signal, h.srv, h.http.Config, make(chan error), h.srv.cfg); err != nil {
		b.Fatal(err)
	}
	var elapsed []time.Duration
	for range sockets {
		r := <-closed
		if r.code != websocket.StatusServiceRestart {
			b.Fatalf("close %d", r.code)
		}
		elapsed = append(elapsed, r.at.Sub(start))
	}
	slices.Sort(elapsed)
	b.Logf("1012 after SIGTERM %v", elapsed)
	for i, d := range elapsed {
		if d < time.Duration(5+i)*time.Second {
			b.Fatalf("early restart in slot %d", i)
		}
	}
}
