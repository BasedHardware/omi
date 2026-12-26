package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"testing"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type rolloverTrace struct {
	Frames    []any          `json:"frames"`
	Legs      []recordedLeg  `json:"legs"`
	Reply     string         `json:"reply"`
	Start     map[string]any `json:"start"`
	End       map[string]any `json:"end"`
	Successor map[string]any `json:"successor"`
}

func TestRollover(t *testing.T) {
	var records struct {
		Path   string          `json:"path"`
		Traces []rolloverTrace `json:"traces"`
	}
	raw, err := os.ReadFile("testdata/rollover.json")
	if err != nil || json.Unmarshal(raw, &records) != nil || len(records.Traces) != 2 {
		t.Fatal("rollover traces", err)
	}
	h := queuetest.Open(t, queuetest.Policy(), finalization.Declaration(finalizationdocs.Causes()...))
	for i, trace := range records.Traces {
		t.Run(fmt.Sprint(i), func(t *testing.T) { trace.play(t, browserRig(t, h.Store, "en"), records.Path) })
	}
}

func (trace rolloverTrace) play(t *testing.T, f *replayRig, path string) {
	t.Helper()
	c, frames := f.startSession(t, path, trace.Frames, nil)
	leg := trace.Legs[0]
	p := f.nextLeg(t, leg)
	sameTrace(t, f.browserState(t, nil, "", endID, false), trace.Start)
	send(t, c, websocket.TextMessage, []byte("{}"))
	pcm := bytes.Repeat([]byte{16, 0}, 16000)
	f.wallTime.delta.Add(int64(500 * time.Millisecond))
	send(t, c, websocket.BinaryMessage, pcm)
	sameTrace(t, readReplay(t, p, websocket.BinaryMessage), pcm)
	send(t, p, websocket.TextMessage, []byte(`{"tokens":[]}`))
	send(t, c, websocket.TextMessage, []byte(`{"type":"end_checkpoint","version":1,"end_id":"`+endID+`"}`))
	sameTrace(t, liveJSON(t, readReplay(t, p, websocket.TextMessage)), leg.Wire[2])
	send(t, p, websocket.TextMessage, []byte(`{"tokens":[{"text":"<fin>","is_final":true}]}`))
	sameTrace(t, liveJSON(t, readReplay(t, c, websocket.TextMessage)), frames[0])
	f.wallTime.delta.Add(int64(20 * time.Millisecond))
	send(t, c, websocket.BinaryMessage, pcm)
	event := liveValue[map[string]any](t, liveJSON(t, readReplay(t, c, websocket.TextMessage)))
	cid := liveValue[string](t, event["conversation_id"])
	rid := liveValue[string](t, event["recording_session_id"])
	if len(cid) != 36 || len(rid) != 36 || cid == rid || cid == f.localLive.binding.Conversation {
		t.Fatal("generation IDs")
	}
	normalize := func(v any) any {
		raw, err := json.Marshal(v)
		if err != nil {
			t.Fatal(err)
		}
		return liveJSON(t, bytes.ReplaceAll(bytes.ReplaceAll(raw, []byte(cid), []byte("next")), []byte(rid), []byte("recording")))
	}
	sameTrace(t, normalize(event), frames[1])
	sameTrace(t, readReplay(t, p, websocket.BinaryMessage), pcm)
	send(t, p, websocket.TextMessage, []byte(trace.Reply))
	const nextID = "223e4567-e89b-42d3-a456-426614174000"
	leg.Wire = leg.Wire[2:]
	tail := browserSession{Legs: []recordedLeg{leg}}
	lines := tail.checkpoint(t, c, p, frames[2:], nextID)
	f.sessions.Wait()
	if f.proxied.Load() != 0 {
		t.Fatal("relay")
	}
	old := f.browserState(t, nil, "", endID, false)
	origin := f.localLive.binding.Conversation
	f.localLive.binding.Conversation, f.localLive.binding.Recording = cid, rid
	f.conv, f.session = f.user+"/conversations/"+cid, f.user+"/recording_sessions/"+rid
	next := f.browserState(t, lines, "", nextID, false)
	liveValue[map[string]any](t, old["links"])[cid] = f.read(t, f.user+"/episode_links/"+cid)
	liveValue[map[string]any](t, next["links"])[origin] = f.read(t, f.user+"/episode_links/"+origin)
	sameTrace(t, normalize(old), trace.End)
	sameTrace(t, normalize(next), trace.Successor)
	if lines != nil {
		sameTrace(t, lines, frames[2])
	}
}
