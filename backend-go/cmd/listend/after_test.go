package main

import (
	"bytes"
	"math"
	"sync/atomic"
	"testing"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestFailureAfterSpeech(t *testing.T) {
	h := queuetest.Open(t, queuetest.Policy(), finalization.Declaration(finalizationdocs.Causes()...))
	for _, mode := range []string{"switch", "recover", "retry"} {
		t.Run(mode, func(t *testing.T) {
			traces := readSessions(t, "after_"+mode, 1)
			f := browserRig(t, h.Store, "en")
			tc := traces.Examples[0]
			f.prepareCase(t, mode, tc)
			c, frames := f.startSession(t, traces.Path, tc.Frames, nil)
			leg := tc.Legs[0]
			p := f.nextLeg(t, leg)
			sameTrace(t, f.browserState(t, nil, "", endID, false), traces.States[tc.Start])
			send(t, c, websocket.TextMessage, []byte(traces.Cases[0].Control))
			pcm := bytes.Repeat([]byte{16, 0}, 16000)
			forward := func(leg recordedLeg) {
				sameTrace(t, leg.Wire[1], "pcm")
				send(t, c, websocket.BinaryMessage, pcm)
				sameTrace(t, readReplay(t, p, websocket.BinaryMessage), pcm)
			}
			f.wallTime.delta.Add(int64(500 * time.Millisecond))
			forward(leg)
			send(t, p, websocket.TextMessage, []byte(leg.Prefix))
			first := liveValue[[]any](t, liveJSON(t, readReplay(t, c, websocket.TextMessage)))
			f.wallTime.delta.Add(int64(1500 * time.Millisecond))
			if mode == "recover" {
				send(t, p, websocket.TextMessage, []byte(`{"type":"error","error":"Internal server error"}`))
			} else if err := p.WriteJSON(map[string]any{"error_code": tc.Error}); err != nil {
				t.Fatal(err)
			}
			line := first
			if len(tc.Closed) > 0 {
				tc.terminal(t, c, p, frames[1:])
			} else {
				if len(leg.Wire) == 2 {
					expectClosed(t, p, 1000)
				} else {
					sameTrace(t, string(readReplay(t, p, websocket.TextMessage)), leg.Wire[2])
				}
				p = f.nextLeg(t, tc.Legs[1])
				forward(tc.Legs[1])
				send(t, p, websocket.TextMessage, []byte(tc.Reply))
				line = tc.checkpoint(t, c, p, frames[1:], endID)
				sameTrace(t, line[:1], first)
				at := func(i int) float64 { return liveValue[float64](t, liveValue[map[string]any](t, line[i])["start"]) }
				if math.Abs(at(1)-at(0)-1) > .000002 {
					t.Fatal("sample timeline")
				}
				normalizeWord(t, liveValue[map[string]any](t, first[0]), 0)
			}
			f.sessions.Wait()
			sameTrace(t, f.proxied.Load(), 0)
			sameTrace(t, f.browserState(t, line, "", endID, false), traces.States[tc.End])
			sameTrace(t, first, frames[0])
			if len(line) > 1 {
				sameTrace(t, line, frames[1])
			}
		})
	}
}

func TestLiveTerms(t *testing.T) {
	traces := readSessions(t, "terms", 6)
	h := queuetest.Open(t, queuetest.Policy(), finalization.Declaration(finalizationdocs.Causes()...))
	until := new(atomic.Int64)
	for _, tc := range traces.Cases {
		f := browserRig(t, h.Store, "en")
		f.localLive.modulateUntil = until
		traces.Examples[tc.Example].play(t, f, traces.Path, tc, traces.States, endID)
	}
}
