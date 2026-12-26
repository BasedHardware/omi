package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"testing"
	"time"

	"github.com/gorilla/websocket"
	"golang.org/x/time/rate"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const endID = "123e4567-e89b-42d3-a456-426614174000"

func sameTrace(t *testing.T, got, want any) {
	t.Helper()
	a, ea := json.Marshal(got)
	b, eb := json.Marshal(want)
	if ea != nil || eb != nil || !bytes.Equal(a, b) {
		t.Fatalf("got %s want %s", a, b)
	}
}

func (f *replayRig) snapshot(t *testing.T, wordID string) map[string]any {
	t.Helper()
	data := f.read(t, f.conv)
	links := map[string]any{}
	if blob, ok := data["transcript_segments"].(string); ok {
		raw, err := crypt.New(f.localLive.secret).OpenProtectedJSON(f.localLive.binding.Owner, blob)
		var segments []map[string]any
		if err != nil || json.Unmarshal(raw, &segments) != nil || len(segments) != 1 || segments[0]["id"] != wordID {
			t.Fatal("bad stored delta")
		}
		segments[0]["id"] = "word"
		data["transcript_segments"] = segments
		if data["arrival_at"] == nil || data["home_source_version"] == nil {
			t.Fatal("missing stamps")
		}
		data["arrival_at"] = "arrival"
		data["home_source_version"] = "version"
	}
	for _, name := range []string{f.localLive.binding.Conversation, "home_feed_control"} {
		path := f.user + "/episode_links/" + name
		if f.Exists(t, path) {
			link := f.read(t, path)
			if link["generation"] != nil {
				link["generation"] = "generation"
			}
			links[name] = link
		}
	}
	for _, name := range []string{"recorded_start", "recorded_end", "started_at"} {
		if v, ok := data[name].(time.Time); ok {
			data[name] = float64(v.UnixMicro()) / 1e6
		}
	}
	session := f.read(t, f.session)
	if session["uid"] != f.localLive.binding.Owner || session["live_producer_token"] == nil {
		t.Fatal("wrong binding")
	}
	session["uid"] = "owner"
	session["live_producer_token"] = "token"
	for _, name := range []string{"created_at", "updated_at", "lease_expires_at"} {
		stamp, ok := session[name].(time.Time)
		if !ok {
			t.Fatal("missing session clock")
		}
		session[name] = stamp.Sub(f.wall.Now()).Seconds()
	}
	return map[string]any{"session": session, "links": links, "conversation": data}
}

type sessionTrace struct {
	Control string   `json:"control"`
	Reply   string   `json:"reply"`
	Frames  []any    `json:"frames"`
	Wire    []string `json:"wire"`
	Stored  any      `json:"stored"`
	Receipt any      `json:"receipt"`
}

func TestSessionTraces(t *testing.T) {
	var traces struct {
		Cases []struct {
			First   string `json:"first"`
			Control string `json:"control"`
			Reason  string `json:"reason"`
			Example int    `json:"example"`
		} `json:"cases"`
		Examples []json.RawMessage `json:"examples"`
	}
	data, err := os.ReadFile("testdata/sessions.json")
	if err != nil || json.Unmarshal(data, &traces) != nil || len(traces.Cases) != 28 {
		t.Fatal("missing traces", err)
	}
	for i, tc := range traces.Cases {
		t.Run(fmt.Sprint(i), func(t *testing.T) {
			var row sessionTrace
			if err := json.Unmarshal(traces.Examples[tc.Example], &row); err != nil {
				t.Fatal(err)
			}
			row.Control = tc.Control
			row.replay(t, tc.Reason, tc.First)
		})
	}
}

func (row sessionTrace) replay(t *testing.T, reason, first string) {
	t.Helper()
	f := newReplayRig(t)
	l := f.localLive
	l.device = "web"
	l.budget = rate.NewLimiter(rate.Every(10*time.Second), 3)
	l.receipts = redistest.Open(t, os.Getenv)
	path := "/v4/web/listen?language=en&source=phone&sample_rate=16000&codec=pcm16&include_speech_profile=false&client_conversation_id=" + l.binding.Conversation
	c := dialRelay(t, f.url+path, nil)
	defer closeQuietly(c)
	if err := c.WriteJSON(map[string]string{"type": "auth", "token": bearer(f.header.Get("Authorization"))}); err != nil {
		t.Fatal(err)
	}
	var msg any
	if json.Unmarshal(readReplay(t, c, websocket.TextMessage), &msg) != nil {
		t.Fatal("auth")
	}
	sameTrace(t, msg, row.Frames[0])
	var p *websocket.Conn
	select {
	case p = <-f.mock:
		defer closeQuietly(p)
	case <-time.After(3 * time.Second):
		t.Fatal("provider")
	}
	readReplay(t, p, websocket.TextMessage)
	send(t, c, websocket.TextMessage, []byte(row.Control))
	pcm := make([]byte, 32000)
	send(t, c, websocket.BinaryMessage, pcm)
	if row.Wire[0] != "pcm" || !bytes.Equal(readReplay(t, p, websocket.BinaryMessage), pcm) {
		t.Fatal("audio")
	}
	send(t, p, websocket.TextMessage, []byte(row.Reply))
	wordID := ""
	if len(row.Frames) == 4 {
		var delta []map[string]any
		if json.Unmarshal(readReplay(t, c, websocket.TextMessage), &delta) != nil || len(delta) != 1 {
			t.Fatal("delta")
		}
		id, ok := delta[0]["id"].(string)
		if !ok || len(id) != 32 {
			t.Fatal("word id")
		}
		wordID = id
		delta[0]["id"] = "word"
		sameTrace(t, delta, row.Frames[1])
	}
	for i, ack := range row.Frames[len(row.Frames)-2:] {
		if i == 0 && first != "" {
			send(t, c, websocket.TextMessage, []byte(first))
		} else if err := c.WriteJSON(map[string]any{"type": "end_checkpoint", "version": 1, "end_id": endID}); err != nil {
			t.Fatal(err)
		}
		if i == 0 {
			sameTrace(t, string(readReplay(t, p, websocket.TextMessage)), row.Wire[1])
			send(t, p, websocket.TextMessage, []byte(`{"tokens":[{"text":"<fin>","is_final":true}]}`))
		}
		if json.Unmarshal(readReplay(t, c, websocket.TextMessage), &msg) != nil {
			t.Fatal("ack")
		}
		sameTrace(t, msg, ack)
	}
	closeQuietly(c)
	sameTrace(t, string(readReplay(t, p, websocket.TextMessage)), row.Wire[2])
	send(t, p, websocket.TextMessage, []byte(`{"finished":true}`))
	expectClosed(t, p, 1000)
	f.sessions.Wait()
	if f.proxied.Load() != 0 {
		t.Fatal("relayed")
	}
	snapshot := f.snapshot(t, wordID)
	conv, ok := snapshot["conversation"].(map[string]any)
	if !ok {
		t.Fatal("conversation")
	}
	external, ok := conv["external_data"].(map[string]any)
	if !ok {
		t.Fatal("binding")
	}
	if reason != "" {
		sameTrace(t, external["conversation_finalization_reason"], reason)
		delete(external, "conversation_finalization_reason")
	}
	sameTrace(t, snapshot, row.Stored)
	receipt, ok, err := l.receipts.Get(t.Context(), "end_checkpoint:"+l.binding.Owner+":"+endID)
	var value any
	if err != nil || !ok || json.Unmarshal([]byte(receipt), &value) != nil {
		t.Fatal("receipt", err)
	}
	sameTrace(t, value, row.Receipt)
}
