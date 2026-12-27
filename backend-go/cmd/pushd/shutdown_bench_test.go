package main

import (
	"bytes"
	"context"
	"fmt"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/coder/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Run once with -bench PodShutdown -benchtime=1x -timeout=12m. Keep the
// sockets silent during preStop to exercise the SIGTERM fallback too.
func BenchmarkPodShutdown(b *testing.B) {
	if testing.Short() {
		b.Skip("six minutes of real socket traffic")
	}
	cfg, err := readConfig(env(map[string]string{"PUSHD_SHUTDOWN_GRACE": "10s"}))
	if err != nil {
		b.Fatal(err)
	}
	one := 1
	rec := newRecorder(pushd.Settings{WebhookSeconds: &one})
	h := startHarness(b, cfg, rec.sinks())
	const peers = 5
	var sockets [peers]*websocket.Conn
	for i := range sockets {
		sockets[i] = h.dial(b, fmt.Sprintf("uid=peer%d&sample_rate=16000", i))
		defer h.srv.closeNow(sockets[i])
	}
	eventually(b, "all admitted", func() bool { return h.srv.sessions() == peers })
	start := time.Now()
	want := make(map[string]bool)
	for round := range 7 {
		time.Sleep(time.Until(start.Add(time.Duration(round) * time.Minute)))
		for i, ws := range sockets {
			// A distinct full interval each minute and one partial tail per peer.
			size := 32000
			if round == 6 {
				size = 16000
			}
			pcm := bytes.Repeat([]byte{byte(round*peers + i)}, size)
			want[string(pcm)] = true
			send(b, ws, audioFrame(float64(round), pcm))
		}
	}
	eventually(b, "last audio received", func() bool { return value(h.m.frames.WithLabelValues("101")) == float64(len(want)) })
	hook := time.Now()
	if err := requestDrain(b.Context(), strings.TrimPrefix(h.http.URL, "http://")); err != nil {
		b.Fatal(err)
	}
	if h.srv.sessions() != peers || h.srv.remaining(true) != peers || time.Since(hook) < deregister+ackWait {
		b.Fatal("preStop ended early")
	}
	b.Logf("traffic %v, preStop %v", hook.Sub(start), time.Since(hook))
	checkRestartSlots(b, h, sockets[:])
	rec.mu.Lock()
	defer rec.mu.Unlock()
	for _, item := range rec.audio {
		if !want[string(item.Data)] {
			b.Fatal("unexpected or duplicate audio")
		}
		delete(want, string(item.Data))
	}
	if len(want) != 0 {
		b.Fatalf("%d missing batches", len(want))
	}
	b.Logf("%d batches delivered exactly once", len(rec.audio))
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
