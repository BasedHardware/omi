package main

import (
	"strings"
	"testing"
	"time"

	"github.com/coder/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// The audit's interruption points (SCA-8610 L2), each against pusher.py's behaviour at the
// same point. Opcode 203 is sent only when listen asked audio_custody=1 and only after a
// confirmed commit; opcode 204 is never sent (D2).

// opcodes are the reply opcodes a socket received, in order.
func opcodes(frames [][]byte) []byte {
	ops := make([]byte, 0, len(frames))
	for _, f := range frames {
		if len(f) > 0 {
			ops = append(ops, f[0])
		}
	}
	return ops
}

func requireNoCustodyCapability(t *testing.T, frames [][]byte) {
	t.Helper()
	for _, op := range opcodes(frames) {
		if op == 204 {
			t.Fatalf("opcode 204 must never be sent: %v", opcodes(frames))
		}
	}
}

// Commit outcome unknown (settle_durable_commit_unresolved): the window is committed once and
// never rerun, no 203 is sent for it even with audio_custody=1, the socket closes 1011 once,
// and its token stays held: no clear, no seal, no debt marker for the unknown window.
func TestInterruptionCommitOutcomeUnknown(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.writer.errs = []error{pushdcustody.ErrStorage}
	h := startHarness(t, testConfig(), privateCloudSinks(f))
	ws := h.dial(t, "uid=u&sample_rate=16000&audio_custody=1")
	send(t, ws, frameOf(pushd.OpConversationID, "a"))
	send(t, ws, audioFrame(0, seconds(60)))
	send(t, ws, audioFrame(60, seconds(60))) // later audio never reaches storage
	frames, code := readUntilClose(t, ws)
	if code != pushd.CloseInternal {
		t.Fatalf("close = %d, want 1011", code)
	}
	requireNoCustodyCapability(t, frames)
	for _, op := range opcodes(frames) {
		if op == byte(pushd.OpAudioCustodyAck) {
			t.Fatalf("no 203 for a window whose outcome is unknown: %v", opcodes(frames))
		}
	}
	eventually(t, "socket closed", func() bool { return h.srv.sessions() == 0 })
	if f.j.count("commit:") != 1 || f.j.count("clear:") != 0 || f.j.count("seal:") != 0 || f.j.count("mark:") != 0 {
		t.Fatalf("one commit, token held, no release, no debt: %q", f.j.all())
	}
	if f.tokens.token("a") == "" || sessionCount(h.m, "failure", reasonCustody) != 1 {
		t.Fatal("the token stays held and the session counts one custody failure")
	}
}

// Peer gone after commit: listen disconnects while the window's commit is in flight and the
// commit then succeeds. The window is committed once, its 203 cannot be delivered, and the
// committed window still owes its projection debt (pusher.py: "slot ownership precedes the
// ACK: peer departure cannot bypass projection delivery"). The process then clears the exact
// token and seals.
func TestInterruptionPeerGoneAfterCommit(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	gate, started := make(chan struct{}), make(chan struct{}, 1)
	f.writer.block, f.writer.started = gate, started
	h := startHarness(t, testConfig(), privateCloudSinks(f))
	ws := h.dial(t, "uid=u&sample_rate=16000&audio_custody=1")
	send(t, ws, frameOf(pushd.OpConversationID, "a"))
	send(t, ws, audioFrame(0, seconds(60)))
	<-started
	token := f.tokens.token("a")
	if err := ws.CloseNow(); err != nil {
		t.Logf("close: %v", err)
	}
	close(gate)
	eventually(t, "released", func() bool { return f.j.count("seal:a") == 1 })
	requireOrder(t, f.j, "begin:a:"+token, "commit:a", "mark:a", "clear:a:"+token, "seal:a")
	if f.j.count("commit:") != 1 || f.j.count("mark:a") != 1 || f.j.count("abandon:") != 0 {
		t.Fatalf("one commit, one debt marker, no abandon: %q", f.j.all())
	}
}

// SIGTERM mid-commit: shutdown starts while a window's commit is in flight, and the commit
// then succeeds. The socket closes 1012; nothing is abandoned while the call is outstanding;
// once it returns the window is not rerun, its debt is marked, and within the custody drain
// grace the exact token is cleared and the record sealed, so no abandon is needed.
func TestInterruptionSIGTERMMidCommit(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	gate, started := make(chan struct{}), make(chan struct{}, 1)
	f.writer.block, f.writer.started = gate, started
	h := startHarness(t, testConfig(), privateCloudSinks(f))
	ws := h.dial(t, "uid=u&sample_rate=16000&audio_custody=1")
	send(t, ws, frameOf(pushd.OpConversationID, "a"))
	send(t, ws, audioFrame(0, seconds(60)))
	<-started
	token := f.tokens.token("a")
	ended := make(chan error, 1)
	go func() { ended <- h.srv.shutdown(t.Context()) }()
	time.Sleep(100 * time.Millisecond)
	if f.j.count("abandon:") != 0 || f.j.count("clear:") != 0 {
		t.Fatalf("no release while the commit is outstanding: %q", f.j.all())
	}
	close(gate)
	frames, code := readUntilClose(t, ws)
	if code != pushd.CloseServiceRestart {
		t.Fatalf("close = %d, want 1012", code)
	}
	requireNoCustodyCapability(t, frames)
	if err := <-ended; err != nil {
		t.Fatalf("shutdown: %v", err)
	}
	requireOrder(t, f.j, "commit:a", "mark:a", "clear:a:"+token, "seal:a")
	if f.j.count("commit:") != 1 || f.tokens.wasAbandoned(token) {
		t.Fatalf("committed once and released, not abandoned: %q", f.j.all())
	}
}

// Reconnect mid-conversation: listen reconnects and continues conversation a on a new socket
// while the first socket's release is still owed. Each socket mints its own token and its own
// custody root, so object names never collide; each clears only its own exact token, and a
// seal that finds the other producer pending is retried, never forced.
func TestInterruptionReconnectMidConversation(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.tokens.setSeal(sealProducerPending)
	h := startHarness(t, testConfig(), privateCloudSinks(f))
	first := h.dial(t, "uid=u&sample_rate=16000")
	send(t, first, frameOf(pushd.OpConversationID, "a"))
	send(t, first, audioFrame(0, seconds(1)))
	eventually(t, "first token", func() bool { return f.tokens.token("a") != "" })
	tokenFirst := f.tokens.token("a")
	second := h.dial(t, "uid=u&sample_rate=16000")
	send(t, second, frameOf(pushd.OpConversationID, "a"))
	send(t, second, audioFrame(1, seconds(1)))
	hangUp(t, first)
	eventually(t, "first released", func() bool { return f.j.count("seal:a") >= 1 })
	eventually(t, "second token", func() bool { return f.j.count("begin:a:") == 2 })
	entries := f.j.all()
	tokenSecond := ""
	for _, e := range entries {
		if token, ok := strings.CutPrefix(e, "begin:a:"); ok && token != tokenFirst {
			tokenSecond = token
		}
	}
	if tokenSecond == "" || tokenSecond == tokenFirst {
		t.Fatalf("the reconnect must mint its own token: %q", entries)
	}
	if f.j.count("clear:a:"+tokenSecond) != 0 {
		t.Fatalf("the first socket must never clear the reconnect's token: %q", entries)
	}
	f.tokens.setSeal(sealDone)
	hangUp(t, second)
	eventually(t, "second released", func() bool { return f.j.count("clear:a:"+tokenSecond) == 1 })
	eventually(t, "sealed", func() bool { return value(h.m.custodySeals.WithLabelValues("sealed")) >= 1 })
	roots := f.writer.roots()
	if len(roots) != 2 || roots[0] == roots[1] {
		t.Fatalf("each socket commits under its own custody root: %q", roots)
	}
	if f.j.count("clear:a:"+tokenFirst) != 1 || f.j.count("abandon:") != 0 {
		t.Fatalf("each socket clears exactly its own token once: %q", f.j.all())
	}
}

// 203 is opt-in: without audio_custody=1 a committed window sends nothing, so the first
// frame listen sees after a full window is the 104 reply.
func TestNoAudioCustodyAckWithoutTheOptIn(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	h := startHarness(t, testConfig(), privateCloudSinks(f))
	ws := h.dial(t, "uid=u&sample_rate=16000")
	send(t, ws, frameOf(pushd.OpConversationID, "a"))
	send(t, ws, audioFrame(0, seconds(60)))
	send(t, ws, frameOf(pushd.OpProcess, `{"conversation_id":"a","finalization_job_id":"j","dispatch_generation":1}`))
	if reply := readOne(t, ws); len(reply) < 4 || reply[0] != byte(pushd.OpFinalizationResult) {
		t.Fatalf("first frame = %v, want the 104 reply and no 203", reply[:min(len(reply), 4)])
	}
	if f.j.count("commit:a") != 1 {
		t.Fatalf("journal = %q", f.j.all())
	}
	if err := ws.Close(websocket.StatusNormalClosure, ""); err != nil {
		t.Logf("close: %v", err)
	}
}

// A window the writer refuses as not the one sealed (pushd.ErrCustodyWindow) is handled as an
// unknown outcome: never rerun, no 203, the socket closes 1011 and the token stays held. The
// writer refuses it before any storage call today, but the session does not rely on that.
func TestRefusedSealedWindowLatchesLikeAnUnknownOutcome(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.writer.errs = []error{pushd.ErrCustodyWindow}
	h := startHarness(t, testConfig(), privateCloudSinks(f))
	ws := h.dial(t, "uid=u&sample_rate=16000&audio_custody=1")
	send(t, ws, frameOf(pushd.OpConversationID, "a"))
	send(t, ws, audioFrame(0, seconds(60)))
	frames, code := readUntilClose(t, ws)
	if code != pushd.CloseInternal {
		t.Fatalf("close = %d, want 1011", code)
	}
	for _, op := range opcodes(frames) {
		if op == byte(pushd.OpAudioCustodyAck) || op == 204 {
			t.Fatalf("no 203 or 204 for a refused window: %v", opcodes(frames))
		}
	}
	eventually(t, "socket closed", func() bool { return h.srv.sessions() == 0 })
	if f.j.count("commit:") != 1 || f.j.count("clear:") != 0 || f.j.count("seal:") != 0 || f.j.count("mark:") != 0 ||
		f.tokens.token("a") == "" || value(h.m.custodyWindows.WithLabelValues("unresolved")) != 1 {
		t.Fatalf("one attempt, token held, nothing released: %q", f.j.all())
	}
}
