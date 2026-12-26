package main

import (
	"fmt"
	"testing"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestCustomSession(t *testing.T) {
	traces := readSessions(t, "custom", 6)
	h := queuetest.Open(t, queuetest.Policy(), finalization.Declaration(finalizationdocs.Causes()...))
	for i, sample := range traces.Cases {
		t.Run(fmt.Sprint(i), func(t *testing.T) {
			tc := traces.Examples[sample.Example]
			f := browserRig(t, h.Store, "en")
			data := f.read(t, f.user)
			liveValue[map[string]any](t, data["transcription_preferences"])["uses_custom_stt"] = true
			f.set(t, f.user, data)
			c, frames := f.startSession(t, traces.Path+"&custom_stt=enabled", tc.Frames, nil)
			sameTrace(t, f.browserState(t, nil, "", endID, false), traces.States[tc.Start])
			f.wallTime.delta.Add(int64(500 * time.Millisecond))
			send(t, c, websocket.TextMessage, []byte(sample.Control))
			var line []any
			if len(frames) == 2 {
				line = liveValue[[]any](t, liveJSON(t, readReplay(t, c, websocket.TextMessage)))
				sameTrace(t, liveValue[map[string]any](t, line[0])["end"], .5)
			}
			if err := c.WriteJSON(map[string]any{"type": "end_checkpoint", "version": 1, "end_id": endID}); err != nil {
				t.Fatal(err)
			}
			sameTrace(t, liveJSON(t, readReplay(t, c, websocket.TextMessage)), frames[len(frames)-1])
			closeQuietly(c)
			f.sessions.Wait()
			if len(f.mock) != 0 || f.proxied.Load() != 0 {
				t.Fatal("unexpected upstream")
			}
			sameTrace(t, f.browserState(t, line, "", endID, false), traces.States[tc.End])
			if line != nil {
				sameTrace(t, line, frames[0])
			}
		})
	}
}
