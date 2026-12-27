package main

import (
	"context"
	"errors"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/coder/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func TestListenRefusesBadQueryBeforeUpgradeAndClosesAfterAcceptLikePython(t *testing.T) {
	t.Parallel()
	h := startHarness(t, testConfig(), newRecorder(pushd.Settings{}).sinks())
	ctx, cancel := context.WithTimeout(context.Background(), ioTimeout)
	defer cancel()
	url := "ws" + strings.TrimPrefix(h.http.URL, "http") + "/v1/trigger/listen?sample_rate=16000"
	_, resp, err := websocket.Dial(ctx, url, nil)
	closeBody(t, resp)
	if err == nil || resp == nil || resp.StatusCode != http.StatusForbidden {
		t.Fatalf("missing uid: err=%v resp=%v", err, resp)
	}

	for query, want := range map[string]websocket.StatusCode{
		"uid=u&sample_rate=4000":                   pushd.ClosePolicy,
		"uid=u&sample_rate=16000&audio_custody=2":  pushd.ClosePolicy,
		"uid=u&sample_rate=16000&audio_timeline=3": pushd.ClosePolicy,
	} {
		if _, code := readUntilClose(t, h.dial(t, query)); code != want {
			t.Errorf("%s: close %d, want %d", query, code, want)
		}
	}

	ws := h.dial(t, "uid=u&sample_rate=16000&audio_timeline=2")
	if got := readOne(t, ws); string(got) != string(pushd.AudioTimelineAckFrame()) {
		t.Fatalf("first frame = %q, want the 202 ack", got)
	}
	hangUp(t, ws)

	h.srv.beginDrain()
	frames, code := readUntilClose(t, h.dial(t, "uid=u&audio_timeline=2"))
	if code != pushd.CloseGoingAway || len(frames) != 1 {
		t.Fatalf("draining socket: frames=%d close=%d; want the ack then 1001", len(frames), code)
	}
}

func TestListenRefusesOverCapacityWith1013(t *testing.T) {
	t.Parallel()
	cfg := testConfig()
	cfg.maxSessions = 1
	h := startHarness(t, cfg, newRecorder(pushd.Settings{}).sinks())
	first := h.dial(t, "uid=u")
	eventually(t, "first session", func() bool { return h.srv.sessions() == 1 })
	if _, code := readUntilClose(t, h.dial(t, "uid=v")); code != pushd.CloseTryAgainLater {
		t.Fatalf("second socket close = %d, want 1013", code)
	}
	hangUp(t, first)
}

func TestFramesReachEverySinkAndQueuesDrainAfterPeerClose(t *testing.T) {
	t.Parallel()
	one := 1
	rec := newRecorder(pushd.Settings{WebhookSeconds: &one, AudioApps: true})
	h := startHarness(t, testConfig(), rec.sinks())
	ws := h.dial(t, "uid=u&sample_rate=16000&client_kind=mobile_ios")
	send(t, ws, frameOf(pushd.OpHeartbeat, ""))
	send(t, ws, frameOf(pushd.OpConversationID, "conv"))
	send(t, ws, frameOf(pushd.OpTranscript, `{"segments":[{"text":"a"}]}`))
	for i := range 4 {
		send(t, ws, audioFrame(float64(i), make([]byte, 32000)))
	}
	send(t, ws, audioFrame(4, make([]byte, 16000))) // the end of the recording fills no interval
	send(t, ws, frameOf(pushd.OpSpeakerSample, `{"person_id":"p","conversation_id":"conv","segment_ids":["s"]}`))
	// Close at once: the transcript and speaker queues have not flushed yet. Python keeps
	// consuming after the socket ends; so must pushd.
	if err := ws.Close(websocket.StatusNormalClosure, ""); err != nil {
		t.Fatalf("close: %v", err)
	}
	eventually(t, "session end", func() bool { return sessionCount(h.m, "success", reasonPeer) == 1 })
	transcripts, audio, learned := rec.snapshot()
	if transcripts[sinkIntegrations] != 1 || transcripts[sinkTranscriptWebhook] != 1 {
		t.Fatalf("transcripts = %v", transcripts)
	}
	if audio != 7 || learned != 1 {
		t.Fatalf("audio=%d (4 webhook + 1 app + the end for each) learned=%d", audio, learned)
	}
	rec.mu.Lock()
	memoryID := rec.transcripts[sinkIntegrations][0].MemoryID
	rec.mu.Unlock()
	if memoryID != "conv" {
		t.Fatal("transcript must route by the session conversation id")
	}
	if got := value(h.m.frames.WithLabelValues("101")); got != 5 {
		t.Fatalf("audio frames counted = %v", got)
	}
}

func TestInvalidFrameCloseCodesMatchPython(t *testing.T) {
	t.Parallel()
	h := startHarness(t, testConfig(), socketSettings(t))
	for _, bad := range [][]byte{frameOf(999, ""), frameOf(pushd.OpTranscript, `{"segments":3}`)} {
		ws := h.dial(t, "uid=u")
		send(t, ws, bad)
		if _, code := readUntilClose(t, ws); code != pushd.CloseUnsupported {
			t.Fatalf("close = %d, want 1003", code)
		}
	}
	ws := h.dial(t, "uid=u")
	ctx, cancel := context.WithTimeout(context.Background(), ioTimeout)
	defer cancel()
	if err := ws.Write(ctx, websocket.MessageText, []byte("{}")); err != nil {
		t.Fatal(err)
	}
	if _, code := readUntilClose(t, ws); code != pushd.CloseInternal {
		t.Fatalf("text frame close = %d, want 1011", code)
	}
	eventually(t, "protocol outcomes", func() bool {
		return sessionCount(h.m, "cancelled", reasonProtocol) == 2 && sessionCount(h.m, "failure", reasonApplication) == 1
	})
}

func TestOversizedFrameClosesWith1009(t *testing.T) {
	t.Parallel()
	cfg := testConfig()
	cfg.maxFrameBytes = 1024
	h := startHarness(t, cfg, socketSettings(t))
	ws := h.dial(t, "uid=u")
	send(t, ws, audioFrame(0, make([]byte, 2048)))
	ctx, cancel := context.WithTimeout(t.Context(), ioTimeout)
	defer cancel()
	_, _, err := ws.Read(ctx)
	if closeErr, ok := errors.AsType[websocket.CloseError](err); !ok || closeErr.Code != websocket.StatusMessageTooBig || closeErr.Reason != "" {
		t.Fatalf("close = %v, want 1009 with an empty reason", err)
	}
}

func TestSilentUpstreamClosesWith1011AfterReceiveTimeout(t *testing.T) {
	t.Parallel()
	cfg := testConfig()
	cfg.receiveTimeout = 150 * time.Millisecond
	h := startHarness(t, cfg, newRecorder(pushd.Settings{}).sinks())
	ws := h.dial(t, "uid=u")
	send(t, ws, frameOf(pushd.OpHeartbeat, ""))
	if _, code := readUntilClose(t, ws); code != pushd.CloseInternal {
		t.Fatalf("close = %d, want 1011", code)
	}
	eventually(t, "timeout outcome", func() bool { return sessionCount(h.m, "failure", reasonReceiveTimeout) == 1 })
}

func TestSettingsFailureClosesWith1011(t *testing.T) {
	t.Parallel()
	rec := newRecorder(pushd.Settings{})
	rec.settingsErr = errors.New("store down")
	h := startHarness(t, testConfig(), rec.sinks())
	if _, code := readUntilClose(t, h.dial(t, "uid=u")); code != pushd.CloseInternal {
		t.Fatalf("close = %d, want 1011", code)
	}
}

func TestDelayedPlatform104RepliesJobQueuedAndTouchesNothing(t *testing.T) {
	t.Parallel()
	h := startHarness(t, testConfig(), shadowSinks(pushd.Settings{}))
	ws := h.dial(t, "uid=u&record_close_protocol=3")
	send(t, ws, frameOf(pushd.OpProcess, `{"conversation_id":"c","record_close_only":true,"request_id":"r",`+
		`"phase":"prepare","watermark":0}`))
	if got := readOne(t, ws); string(got) != string(pushd.RecordCloseResultFrame("c", "r", pushd.ClosePrepare, "unsupported", 0)) {
		t.Fatalf("206 = %q", got)
	}
	// The next frame read must be the legacy reply. A reply to the external
	// notice would appear first on this same socket.
	send(t, ws, frameOf(pushd.OpProcess, `{"conversation_id":"close","finalization_route":"external"}`))
	send(t, ws, frameOf(pushd.OpProcess, `{"conversation_id":"c","finalization_job_id":"j","dispatch_generation":1}`))
	if got := readOne(t, ws); string(got) != "\xc9\x00\x00\x00"+`{"conversation_id": "c", "error": "job_queued", "terminal": false}` {
		t.Fatalf("legacy reply = %q", got)
	}
	send(t, ws, frameOf(pushd.OpProcess, `{"conversation_id":"keyed","byok_keys":{"google":"synthetic-key"}}`))
	if got := readOne(t, ws); string(got) != "\xc9\x00\x00\x00"+`{"conversation_id": "keyed", "error": "durable_job_required"}` {
		t.Fatalf("legacy rejection = %q", got)
	}
	for _, labels := range [][2]string{{"external", "false"}, {"unexpected", "false"}, {"unexpected", "true"}} {
		if count := value(h.m.finalizationRequests.WithLabelValues(labels[0], labels[1])); count != 1 {
			t.Fatalf("metric %v = %v", labels, count)
		}
	}
	hangUp(t, ws)
}

func TestPrivateCloudSessionsAreCountedAsUnported(t *testing.T) {
	t.Parallel()
	h := startHarness(t, testConfig(), newRecorder(pushd.Settings{PrivateCloudSync: true}).sinks())
	ws := h.dial(t, "uid=u")
	send(t, ws, audioFrame(0, make([]byte, 64)))
	hangUp(t, ws)
	eventually(t, "unported count", func() bool {
		return value(h.m.unported.WithLabelValues("private_cloud_custody")) == 1
	})
}

func TestDefaultSocketAcceptsPythonHeartbeatLimit(t *testing.T) {
	t.Parallel()
	cfg, err := readConfig(env(nil))
	if err != nil {
		t.Fatal(err)
	}
	h := startHarness(t, cfg, socketSettings(t))
	ws := h.dial(t, "uid=123")
	send(t, ws, frameOf(pushd.OpHeartbeat, strings.Repeat("x", (16<<20)-4)))
	send(t, ws, frameOf(pushd.OpProcess, `{"conversation_id":"r","record_close_only":true,"request_id":"probe","phase":"prepare","watermark":0}`))
	readOne(t, ws)
	hangUp(t, ws)
}

func TestJSONFrameWhitespacePython(t *testing.T) {
	t.Parallel()
	h := startHarness(t, testConfig(), socketSettings(t))
	for _, op := range []pushd.Opcode{pushd.OpTranscript, pushd.OpProcess, pushd.OpSpeakerSample} {
		const body = `{"segments":[]}`
		for _, prefix := range []string{"\u00a0", "\v"} {
			ws := h.dial(t, "uid=123")
			send(t, ws, frameOf(op, prefix+body))
			ctx, cancel := context.WithTimeout(t.Context(), ioTimeout)
			_, _, err := ws.Read(ctx)
			cancel()
			if websocket.CloseStatus(err) != pushd.CloseUnsupported {
				t.Errorf("%d after %q: got %v, want 1003", op, prefix, err)
				hangUp(t, ws)
			}
		}
	}
}

func TestUnhashableClosePhasePython(t *testing.T) {
	t.Parallel()
	h := startHarness(t, testConfig(), socketSettings(t))
	for _, phase := range []string{"[]", "{}"} {
		ws := h.dial(t, "uid=123")
		send(t, ws, frameOf(pushd.OpProcess, `{"conversation_id":"r","record_close_only":true,"request_id":"probe","phase":`+phase+`,"watermark":0}`))
		if _, code := readUntilClose(t, ws); code != pushd.CloseInternal {
			t.Errorf("phase %s: close = %d, want 1011", phase, code)
		}
	}
}
