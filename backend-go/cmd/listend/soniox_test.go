package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenlive"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

const replaySection = `"soniox_replay":{"mode":"replay_only","percent":0,"language":"en"},`

func replayPin(t *testing.T, section string) (policyPin, bool) {
	t.Helper()
	t.Setenv("OMI_ENV_STAGE", "prod")
	t.Setenv("OMI_DEPLOYMENT", "")
	name := policyFixture(t, strings.Replace(validPolicy, "{", "{"+section, 1))
	return loadPolicy(name, "based-hardware", "omi-uc1", policyNow())
}

func TestSonioxReplayRequiresPinnedZero(t *testing.T) {
	for _, bad := range []string{
		strings.Replace(replaySection, ":0", ":1", 1),
		strings.Replace(replaySection, `"percent":0,`, "", 1),
		strings.Replace(replaySection, ":0", ":null", 1),
		strings.Replace(replaySection, "replay_only", "live", 1),
		strings.Replace(replaySection, `"en"`, `"unsupported"`, 1),
		strings.Replace(replaySection, "{", `{"api_key":"ignored",`, 1),
	} {
		if _, ok := replayPin(t, bad); ok {
			t.Fatal("unsafe section admitted")
		}
	}
	if p, ok := replayPin(t, ""); !ok || p.policy.SonioxReplay != nil {
		t.Fatal("batch-only snapshot changed")
	}
	p, ok := replayPin(t, replaySection)
	if !ok {
		t.Fatal("replay policy rejected")
	}
	stream, _, err := soniox.Open(*p.policy.SonioxReplay, p.current, policyNow())
	if err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(p.path, []byte("{}"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err = stream.Audio(policyNow(), []byte{1, 2}); !errors.Is(err, soniox.ErrPolicy) {
		t.Fatal("continued on replacement")
	}
}

// Replay both provider implementations against the same synthetic input.
// All sockets are loopback. Both writers share only synthetic fixtures and emulators.
func TestSonioxPythonDurableReplay(t *testing.T) {
	python := os.Getenv("LISTEND_TEST_PYTHON")
	if python == "" {
		t.Skip("set LISTEND_TEST_PYTHON to the backend interpreter")
	}
	store := docstoretest.Open(t)
	project := strings.Split(store.Raw.Doc("a/b").Path, "/")[1]
	p, ok := replayPin(t, replaySection)
	if !ok {
		t.Fatal("missing replay policy")
	}
	now := policyNow()
	stream, config, err := soniox.Open(*p.policy.SonioxReplay, p.current, now)
	if err != nil {
		t.Fatal(err)
	}
	pcm := bytes.Repeat([]byte{1, 0}, 16000)
	partial, err := stream.Audio(now, pcm[:1])
	if err != nil || partial.Data != nil {
		t.Fatal("partial sample emitted")
	}
	audio, err := stream.Audio(now, pcm[1:])
	if err != nil || !audio.Binary || !bytes.Equal(audio.Data, pcm) {
		t.Fatal("PCM order")
	}
	final, err := stream.Finalize(now)
	if err != nil || final.Binary {
		t.Fatal("checkpoint")
	}
	responses := []json.RawMessage{
		[]byte(`{"tokens":[{"text":"Hel","start_ms":10,"end_ms":95,"speaker":"1","language":"en","is_final":true},{"text":"lo"}]}`),
		[]byte(`{"tokens":[{"text":"lo","start_ms":95,"end_ms":180,"speaker":1,"language":"en","is_final":true},{"text":" monde","translation_status":"translation","is_final":true},{"text":" world"}]}`),
		[]byte(`{"tokens":[{"text":" world","start_ms":240,"end_ms":380,"speaker":"1","language":"en","is_final":true},{"text":"<fin>","is_final":true}]}`),
		[]byte(`{"tokens":[{"text":" Nice","start_ms":400,"end_ms":545,"speaker":"2","language":"en","is_final":true},{"text":"!","start_ms":545,"end_ms":600,"speaker":2,"language":"fr","is_final":true}],"total_audio_proc_ms":1700}`),
		[]byte(`{"tokens":[{"text":" Again","start_ms":710,"end_ms":930,"speaker":"1","language":"en","is_final":true}],"finished":true}`),
	}
	var batches [][]soniox.Segment
	for i, raw := range responses {
		if i == len(responses)-1 {
			end, pending, finishErr := stream.Finish(now)
			batches = append(batches, pending.Batches...)
			if finishErr != nil || end.Binary || end.Data == nil || len(end.Data) != 0 {
				t.Fatal("end marker")
			}
		}
		out, receiveErr := stream.Receive(now, raw)
		if receiveErr != nil || out.Checkpoint != (i == 2) || out.Finished != (i == len(responses)-1) {
			t.Fatalf("response %d: %v", i, receiveErr)
		}
		batches = append(batches, out.Batches...)
	}
	var key [32]byte
	if _, err = rand.Read(key[:]); err != nil {
		t.Fatal(err)
	}
	secret := hex.EncodeToString(key[:])
	native := nativeReplay(t, store, project, secret, p, audio, batches)
	payload, err := json.Marshal(map[string]any{"native": native, "secret": secret, "config": json.RawMessage(config.Data), "audio": audio.Data, "finalize": json.RawMessage(final.Data), "responses": responses, "batches": batches})
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, python, "testdata/soniox_replay.py", project)
	ready, signal, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer closeQuietly(ready)
	cmd.ExtraFiles = []*os.File{signal}
	in, err := cmd.StdinPipe()
	if err != nil {
		t.Fatal(err)
	}
	defer closeQuietly(in)
	var output bytes.Buffer
	cmd.Stdout, cmd.Stderr = &output, &output
	cmd.Env = []string{"PATH=" + os.Getenv("PATH"), "FIRESTORE_EMULATOR_HOST=" + os.Getenv("FIRESTORE_EMULATOR_HOST"), "REDIS_TEST_ADDR=" + os.Getenv("REDIS_TEST_ADDR"), "REDIS_TEST_PASSWORD=" + os.Getenv("REDIS_TEST_PASSWORD"), "PYTHONDONTWRITEBYTECODE=1"}
	if err = cmd.Start(); err != nil {
		t.Fatal(err)
	}
	closeQuietly(signal)
	waited := false
	defer func() {
		if !waited {
			cancel()
			if waitErr := cmd.Wait(); waitErr != nil {
				t.Errorf("Python replay: %v\n%s", waitErr, output.String())
			}
		}
	}()
	if _, err = in.Write(append(payload, '\n')); err != nil {
		t.Fatal(err)
	}
	var ack [1]byte
	if _, err = io.ReadFull(ready, ack[:]); err != nil || ack[0] != 'R' {
		t.Fatal("Python setup failed")
	}
	session, err := store.Raw.Doc("users/python/recording_sessions/resumed").Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	predecessor, ok := session.Data()["live_producer_token"].(string)
	if !ok || predecessor == "" {
		t.Fatal("missing predecessor")
	}
	// Reverse direction: decrypt a Python-authored transcript and receipt
	// before applying the next speaker. A restarted receiver owns no old proof.
	cfg := docstore.Config{Project: project, Emulator: os.Getenv("FIRESTORE_EMULATOR_HOST")}
	binding := listenlive.Binding{Predecessor: predecessor, Owner: "python", Conversation: "resume", Recording: "resumed", Connection: "replay", Origin: now}
	resumed, err := listenlive.OpenReplay(t.Context(), cfg, binding, secret, clock.Fixed{T: now.Add(time.Second)}, *p.policy.SonioxReplay, p.current)
	if err != nil {
		t.Fatal(err)
	}
	defer closeQuietly(resumed)
	if err = resumed.Bind(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err = resumed.Accept(0, audio); err != nil {
		t.Fatal(err)
	}
	if dup, e := resumed.Append(t.Context(), "word-1-0", batches[1][0]); e != nil || len(dup.Segments) != 0 {
		t.Fatal("Python receipt lost")
	}
	if _, err = io.WriteString(in, "race\n"); err != nil {
		t.Fatal(err)
	}
	delta, err := resumed.Append(t.Context(), "word-2-0", batches[2][0])
	if err != nil || len(delta.Segments) != 2 || delta.Segments[0]["text"] != "Hello world" || delta.Segments[1]["text"] != "Nice!" {
		t.Fatal("Python encrypted resume failed")
	}
	if _, err = io.WriteString(in, "takeover\n"); err != nil {
		t.Fatal(err)
	}
	waited = true
	if err = cmd.Wait(); err != nil {
		t.Fatalf("Python replay: %v\n%s", err, output.String())
	}
	if err = resumed.Bind(t.Context()); !errors.Is(err, listenlive.ErrFenced) {
		t.Fatal("stale Go predecessor accepted")
	}
	if _, err = resumed.Append(t.Context(), "stale", batches[3][0]); !errors.Is(err, listenlive.ErrFenced) {
		t.Fatal("stale Go writer accepted")
	}
}

func nativeReplay(t *testing.T, store docstoretest.Bench, project, secret string, p policyPin, audio soniox.Frame, batches [][]soniox.Segment) map[string]any {
	t.Helper()
	ctx := t.Context()
	redis := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "native")
	if err := redis.SetEX(ctx, "listen:conv_epoch:"+uid+":replay", "synthetic:17", time.Minute); err != nil {
		t.Fatal(err)
	}
	origin := policyNow()
	user := store.Raw.Doc("users/" + uid)
	ref := user.Collection("conversations").Doc("replay")
	if _, err := user.Set(ctx, map[string]any{"data_protection_level": "enhanced", "private_cloud_sync_enabled": true}); err != nil {
		t.Fatal(err)
	}
	if _, err := ref.Set(ctx, map[string]any{"live_producer_version": 1, "id": "replay", "status": "in_progress", "started_at": origin, "arrival_at": origin, "data_protection_level": "enhanced", "client_processing": map[string]any{"stale": true}}); err != nil {
		t.Fatal(err)
	}
	wall := &clock.Fixed{T: origin}
	var reads, writes atomic.Int64
	accounting := docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
		Write:   func(_, _, _ string) { writes.Add(1) },
	}
	// The SDK's environment shortcut drops interceptors. Use the same
	// explicit emulator endpoint as docstoretest.OpenAccounted.
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	t.Setenv("FIRESTORE_EMULATOR_HOST", "")
	live, err := listenlive.OpenReplay(ctx, docstore.Config{Project: project, Emulator: host}, listenlive.Binding{Owner: uid, Recording: "recording", Conversation: "replay", Connection: "replay", Origin: origin}, secret, wall, *p.policy.SonioxReplay, p.current, accounting)
	t.Setenv("FIRESTORE_EMULATOR_HOST", host)
	if err != nil {
		t.Fatal(err)
	}
	defer closeQuietly(live)
	if err = live.Bind(ctx); err != nil {
		t.Fatal(err)
	}
	wall.T = origin.Add(time.Second)
	if err = live.Bind(ctx); err != nil {
		t.Fatal(err)
	}
	session, err := user.Collection("recording_sessions").Doc("recording").Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if err = live.Accept(0, audio); err != nil {
		t.Fatal(err)
	}
	conn := make(chan *websocket.Conn, 1)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		u := websocket.Upgrader{}
		ws, upgradeErr := u.Upgrade(w, req, nil)
		if upgradeErr == nil {
			conn <- ws
		}
	}))
	defer server.Close()
	reader, resp, err := websocket.DefaultDialer.DialContext(ctx, wsURL(server.URL), nil)
	if resp != nil {
		defer closeQuietly(resp.Body)
	}
	if err != nil {
		t.Fatal(err)
	}
	defer closeQuietly(reader)
	sender := <-conn
	defer closeQuietly(sender)
	if err = reader.SetReadDeadline(time.Now().Add(10 * time.Second)); err != nil {
		t.Fatal(err)
	}
	var steps []map[string]any
	for i, batch := range batches {
		if len(batch) != 1 {
			t.Fatal("unexpected callback width")
		}
		link := user.Collection("episode_links").Doc("replay")
		control := user.Collection("episode_links").Doc("home_feed_control")
		if _, err = link.Set(ctx, map[string]any{"home_dirty": false, "episode_id": "retained"}); err != nil {
			t.Fatal(err)
		}
		if _, err = control.Set(ctx, map[string]any{"ready": true, "generation": fmt.Sprint(i), "policy_epoch": "kept", "policy_dirty": true}); err != nil {
			t.Fatal(err)
		}
		reads.Store(0)
		writes.Store(0)
		id := fmt.Sprintf("word-%d-0", i)
		delta, writeErr := live.Deliver(ctx, sender, id, batch[0])
		if writeErr != nil || len(delta.Segments) == 0 {
			t.Fatalf("write %d: %v", i, writeErr)
		}
		kind, data, readErr := reader.ReadMessage()
		if readErr != nil || kind != websocket.TextMessage {
			t.Fatal("missing live text frame")
		}
		snap, getErr := ref.Get(ctx)
		if getErr != nil {
			t.Fatal(getErr)
		}
		expected := int64(3)
		if i == 2 {
			expected = 1
		}
		if reads.Load() != 7 || writes.Load() != expected {
			t.Fatalf("step %d: %d reads, %d writes", i, reads.Load(), writes.Load())
		}
		receipt, e := link.Get(ctx)
		if e != nil {
			t.Fatal(e)
		}
		generation, e := control.Get(ctx)
		if e != nil {
			t.Fatal(e)
		}
		if expected == 3 && (!receipt.UpdateTime.Equal(snap.UpdateTime) || !generation.UpdateTime.Equal(snap.UpdateTime)) {
			t.Fatal("Home receipts outside transcript commit")
		}
		steps = append(steps, map[string]any{"replay": receipt.Data(), "home_feed_control": generation.Data(), "row": snap.Data(), "frame": json.RawMessage(data), "removed": delta.Removed})
		if i == 1 {
			retry, retryErr := live.Deliver(ctx, sender, id, batch[0])
			if retryErr != nil || len(retry.Segments) != 0 {
				t.Fatal("absorbed word replayed")
			}
		}
	}
	return map[string]any{"uid": uid, "steps": steps, "session": session.Data()}
}
