package main

import (
	"bytes"
	"testing"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestMergedSession(t *testing.T) {
	traces := readSessions(t, "multiple", 1)
	h := queuetest.Open(t, queuetest.Policy(), finalization.Declaration(finalizationdocs.Causes()...))
	f := browserRig(t, h.Store, "en")
	tc := traces.Examples[0]
	c, frames := f.startSession(t, traces.Path, tc.Frames, nil)
	leg := tc.Legs[0]
	p := f.nextLeg(t, leg)
	sameTrace(t, f.browserState(t, nil, "", endID, false), traces.States[tc.Start])
	send(t, c, websocket.TextMessage, []byte(traces.Cases[0].Control))
	pcm := bytes.Repeat([]byte{16, 0}, 16000)
	var id, scope any
	var line []any
	for i, reply := range []string{leg.Prefix, tc.Reply} {
		f.wallTime.delta.Add(int64(time.Second))
		sameTrace(t, leg.Wire[i+1], "pcm")
		send(t, c, websocket.BinaryMessage, pcm)
		sameTrace(t, readReplay(t, p, websocket.BinaryMessage), pcm)
		send(t, p, websocket.TextMessage, []byte(reply))
		line = liveValue[[]any](t, liveJSON(t, readReplay(t, c, websocket.TextMessage)))
		word := liveValue[map[string]any](t, line[0])
		if i == 0 {
			id, scope = word["id"], word["speaker_id_scope"]
			normalizeWord(t, word, 0)
			sameTrace(t, line, frames[0])
		} else {
			sameTrace(t, word["id"], id)
			sameTrace(t, word["speaker_id_scope"], scope)
		}
	}
	removal := liveValue[map[string]any](t, liveJSON(t, readReplay(t, c, websocket.TextMessage)))
	ids := liveValue[[]any](t, removal["segment_ids"])
	if len(ids) != 1 || ids[0] == id || len(liveValue[string](t, ids[0])) != 36 {
		t.Fatal("removed segment")
	}
	removed := ids[0]
	ids[0] = "removed"
	sameTrace(t, removal, frames[2])

	tc.checkpoint(t, c, p, frames[3:], endID)
	f.sessions.Wait()
	state := f.browserState(t, line, "", endID, false)
	doc := liveValue[map[string]any](t, state["conversation"])
	key := "live_transcript_replay_receipt"
	raw, err := crypt.New(f.localLive.secret).OpenProtectedJSON(f.localLive.binding.Owner, liveValue[string](t, doc[key]))
	if err != nil {
		t.Fatal(err)
	}
	sameTrace(t, liveJSON(t, raw), map[string]any{"commits": [][]any{{removed}}})
	doc[key] = map[string]any{"commits": [][]string{{"removed"}}}
	sameTrace(t, state, traces.States[tc.End])
	sameTrace(t, line, frames[1])
}
