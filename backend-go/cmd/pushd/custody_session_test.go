package main

import (
	"context"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/coder/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func prefixIndex(entries []string, prefix string) int {
	return slices.IndexFunc(entries, func(e string) bool { return strings.HasPrefix(e, prefix) })
}

// requireOrder fails unless each prefix's first entry follows the previous one's.
func requireOrder(t *testing.T, j *journal, prefixes ...string) {
	t.Helper()
	entries := j.all()
	last := -1
	for _, p := range prefixes {
		i := prefixIndex(entries, p)
		if i < 0 || i <= last {
			t.Fatalf("%q out of order (index %d after %d) in %q", p, i, last, entries)
		}
		last = i
	}
}

// Row 1: the token commits before a byte of its conversation is buffered, a conversation
// switch commits the open window under the conversation being left, and after the socket
// ends the process clears each exact token before sealing.
func TestCustodyRegistersTheTokenBeforeBufferingAndReleasesItAtClose(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	h := startHarness(t, testConfig(), privateCloudSinks(f))
	ws := h.dial(t, "uid=u&sample_rate=16000")
	send(t, ws, audioFrame(0, seconds(1))) // before any 103: the unlinked window, no token
	send(t, ws, frameOf(pushd.OpConversationID, "a"))
	send(t, ws, audioFrame(1, seconds(1)))
	send(t, ws, frameOf(pushd.OpConversationID, "b"))
	send(t, ws, audioFrame(2, seconds(1)))
	hangUp(t, ws)
	eventually(t, "both conversations sealed", func() bool { return f.j.count("seal:") == 2 })
	tokenA, tokenB := tokenOf(t, f.j, "a"), tokenOf(t, f.j, "b")
	requireOrder(t, f.j, "append:", "commit:", "begin:a:", "append:a", "commit:a", "begin:b:", "append:b",
		"commit:b", "clear:a:"+tokenA, "seal:a", "clear:b:"+tokenB, "seal:b")
	if f.j.count("begin:") != 2 || f.j.count("clear:") != 2 || f.j.count("abandon:") != 0 {
		t.Fatalf("journal = %q", f.j.all())
	}
	if f.tokens.token("a") != "" || f.tokens.token("b") != "" {
		t.Fatal("a cleared conversation must hold no token")
	}
}

func tokenOf(t *testing.T, j *journal, cid string) string {
	t.Helper()
	entries := j.all()
	i := prefixIndex(entries, "begin:"+cid+":")
	if i < 0 {
		t.Fatalf("no begin for %s in %q", cid, entries)
	}
	return strings.TrimPrefix(entries[i], "begin:"+cid+":")
}

// Row 1, failure: a failed begin marks the recording failed, audio still commits, and the
// conversation's candidate token is never cleared by this socket: it stays for repair, or
// for shutdown's abandon once the socket has settled.
func TestFailedBeginMarksTheRecordingFailedAndHoldsTheCandidate(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.tokens.setFail("begin", 1)
	h := startHarness(t, testConfig(), privateCloudSinks(f))
	ws := h.dial(t, "uid=u&sample_rate=16000")
	send(t, ws, frameOf(pushd.OpConversationID, "a"))
	send(t, ws, audioFrame(0, seconds(1)))
	hangUp(t, ws)
	eventually(t, "socket closed", func() bool { return h.srv.sessions() == 0 })
	eventually(t, "drain settled", func() bool { return value(h.m.custodyDrains.WithLabelValues("held")) == 1 })
	token := tokenOf(t, f.j, "a")
	requireOrder(t, f.j, "begin:a:", "mark_failed:a", "append:a", "commit:a")
	if f.j.count("clear:") != 0 || f.j.count("seal:") != 0 {
		t.Fatalf("a failed recording must not be cleared or sealed by its socket: %q", f.j.all())
	}
	if err := h.srv.drains.shutdown(t.Context(), time.Second); err != nil {
		t.Fatal(err)
	}
	if !f.tokens.wasAbandoned(token) {
		t.Fatalf("shutdown must abandon the settled socket's exact candidate: %q", f.j.all())
	}
}

// Row 5: an unknown storage outcome is committed once and never rerun. The socket closes
// 1011, its later audio and tail never reach storage, and the token is held, not cleared.
func TestUnknownCommitOutcomeIsNeverRerunHoldsTheTokenAndCloses1011(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.writer.errs = []error{pushdcustody.ErrStorage}
	h := startHarness(t, testConfig(), privateCloudSinks(f))
	ws := h.dial(t, "uid=u&sample_rate=16000")
	send(t, ws, frameOf(pushd.OpConversationID, "a"))
	send(t, ws, audioFrame(0, seconds(60))) // a full window commits at once
	if _, code := readUntilClose(t, ws); code != pushd.CloseInternal {
		t.Fatalf("close = %d, want 1011", code)
	}
	eventually(t, "socket closed", func() bool { return h.srv.sessions() == 0 })
	if got := f.j.count("commit:"); got != 1 {
		t.Fatalf("commits = %d, want exactly one: %q", got, f.j.all())
	}
	if f.j.count("clear:") != 0 || f.j.count("seal:") != 0 || f.tokens.token("a") == "" {
		t.Fatalf("the token must stay held: %q", f.j.all())
	}
	if value(h.m.custodyWindows.WithLabelValues("unresolved")) != 1 || sessionCount(h.m, "failure", reasonCustody) != 1 {
		t.Fatal("the unknown outcome must be counted once, and the session as a custody failure")
	}
}

// Rev 2's TestShutdownWithUnknownStorageOutcome: a storage call still running during
// SIGTERM keeps the token held, with no abandoned_at, until it returns. Once it returns
// (timed out, so the outcome is unknown) the socket is latched and settled, and only then
// is its exact token abandoned.
func TestShutdownWithUnknownStorageOutcome(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	gate, started := make(chan struct{}), make(chan struct{}, 1)
	f.writer.block, f.writer.started = gate, started
	f.writer.errs = []error{pushdcustody.ErrStorage}
	h := startHarness(t, testConfig(), privateCloudSinks(f))
	ws := h.dial(t, "uid=u&sample_rate=16000")
	send(t, ws, frameOf(pushd.OpConversationID, "a"))
	send(t, ws, audioFrame(0, seconds(60)))
	<-started
	token := f.tokens.token("a")
	ended := make(chan error, 1)
	go func() { ended <- h.srv.shutdown(t.Context()) }()
	if _, code := readUntilClose(t, ws); code != pushd.CloseServiceRestart {
		t.Fatalf("close = %d, want 1012", code)
	}
	time.Sleep(200 * time.Millisecond)
	if f.j.count("abandon:") != 0 || f.tokens.wasAbandoned(token) {
		t.Fatal("no abandoned_at while the storage call is outstanding")
	}
	close(gate)
	if err := <-ended; err != nil {
		t.Fatalf("shutdown: %v", err)
	}
	if !f.tokens.wasAbandoned(token) || f.j.count("clear:") != 0 || f.j.count("commit:") != 1 {
		t.Fatalf("after the call returned, the held token is abandoned and nothing reruns: %q", f.j.all())
	}
	requireOrder(t, f.j, "commit:a", "abandon:a:"+token)
}

// Row 9: at SIGTERM, a retained drain whose calls have returned is cancelled and abandoned;
// one still inside a call keeps its token held past the deadline and is never abandoned.
func TestShutdownAbandonsOnlyDrainsWhoseCallsReturned(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.tokens.setFail("clear", 1000) // drain a keeps retrying its exact clear
	stuck := make(chan struct{})
	cfg := testConfig()
	cfg.custodyDrainGrace = 100 * time.Millisecond
	h := startHarness(t, cfg, privateCloudSinks(f))
	wsA := h.dial(t, "uid=u&sample_rate=16000")
	send(t, wsA, frameOf(pushd.OpConversationID, "a"))
	send(t, wsA, audioFrame(0, seconds(1)))
	hangUp(t, wsA)
	eventually(t, "drain a retrying", func() bool { return f.j.count("clear:a") >= 1 })
	f.tokens.setBlock("clear:b", stuck) // drain b's clear never returns
	wsB := h.dial(t, "uid=u&sample_rate=16000")
	send(t, wsB, frameOf(pushd.OpConversationID, "b"))
	send(t, wsB, audioFrame(0, seconds(1)))
	hangUp(t, wsB)
	eventually(t, "both drains retained", func() bool { return value(h.m.custodyDrainsRetained) == 2 })
	tokenA, tokenB := f.tokens.token("a"), f.tokens.token("b")
	ctx, cancel := context.WithTimeout(t.Context(), 2*time.Second)
	defer cancel()
	err := h.srv.shutdown(ctx)
	if err == nil || !strings.Contains(err.Error(), "still inside a call") {
		t.Fatalf("shutdown must report the unsettled drain: %v", err)
	}
	if f.j.count("abandon:a:"+tokenA) != 1 || !f.tokens.wasAbandoned(tokenA) {
		t.Fatalf("the settled drain must be abandoned once: %q", f.j.all())
	}
	close(stuck)
	time.Sleep(200 * time.Millisecond)
	if f.tokens.wasAbandoned(tokenB) || f.j.count("abandon:b:") != 0 {
		t.Fatal("a drain still inside a call at the deadline is never abandoned")
	}
}

// Row 11: a begin or clear whose write committed but whose response was lost leaves this
// socket naming the same exact token: the clear is retried with it and nothing else.
func TestLostTokenResponsesKeepTheExactCandidate(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	clock := &fakeClock{now: time.Unix(1_765_400_000, 0)}
	c := f.session(newMetrics())
	c.now = clock.Now
	f.tokens.lost["clear"] = 1
	if err := c.switchConversation(t.Context(), pushd.ConversationSwitch{To: "a"}); err != nil {
		t.Fatal(err)
	}
	if err := c.audio(t.Context(), pushd.CustodyRun{ConversationID: "a", PCM: seconds(1)}); err != nil {
		t.Fatal(err)
	}
	c.tail(t.Context())
	token := c.minted["a"]
	if c.finish(t.Context(), "a") {
		t.Fatal("a lost clear response must not settle the drain")
	}
	clock.advance(closeRetryMax)
	if !c.finish(t.Context(), "a") {
		t.Fatalf("the retried clear settles: %q", f.j.all())
	}
	clears := 0
	for _, e := range f.j.all() {
		if strings.HasPrefix(e, "clear:") {
			clears++
			if e != "clear:a:"+token {
				t.Fatalf("clear named another token: %q", e)
			}
		}
	}
	if clears != 2 || len(c.outstanding()) != 0 {
		t.Fatalf("clears = %d, outstanding = %v", clears, c.outstanding())
	}

	g := newCustodyFixture()
	g.tokens.lost["begin"] = 1
	lost := g.session(newMetrics())
	if err := lost.audio(t.Context(), pushd.CustodyRun{ConversationID: "a", PCM: seconds(1)}); err != nil {
		t.Fatal(err)
	}
	written := g.tokens.token("a")
	if refs := lost.outstanding(); written == "" || len(refs) != 1 || refs[0].token != written {
		t.Fatalf("a lost begin response must keep the written token %q outstanding: %v", written, refs)
	}
	if !lost.abandon(t.Context()) || !g.tokens.wasAbandoned(written) {
		t.Fatal("abandon must stamp the exact token the lost begin wrote")
	}
}

// Rev 2's TestIdleSocketResumesAfterLeaseLapse: with the lease serving, frames renew at most
// every half lease; after an idle gap past the lease the next frame batch renews the same
// token and the transaction's late-append observation is counted when the window commits.
// With the lease off (production today) no renewal is ever attempted and the token is
// unchanged and held throughout.
func TestIdleSocketResumesAfterLeaseLapse(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name  string
		lease tokenLease
	}{
		{"serve", tokenLease{Active: true, Serving: true, Duration: time.Hour}},
		{"off", tokenLease{}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			f := newCustodyFixture()
			f.tokens.lease = tc.lease
			clock := &fakeClock{now: time.Unix(1_765_400_000, 0)}
			m := newMetrics()
			c := f.session(m)
			c.now = clock.Now
			frame := func() {
				if err := c.audio(t.Context(), pushd.CustodyRun{ConversationID: "a", PCM: seconds(1)}); err != nil {
					t.Fatal(err)
				}
			}
			frame()
			token := f.tokens.token("a")
			clock.advance(10 * time.Minute)
			frame()
			if f.j.count("renew:") != 0 {
				t.Fatalf("no renewal inside half a lease: %q", f.j.all())
			}
			clock.advance(2 * time.Hour) // idle: the lease lapses on purpose
			f.tokens.late = true
			frame()
			if err := c.cut(t.Context()); err != nil {
				t.Fatal(err)
			}
			late := value(m.custodyTokens.WithLabelValues("late_append", "ok"))
			if tc.lease.Active {
				if f.j.index("renew:a:"+token) < 0 || f.j.count("renew:") != 1 || late != 1 {
					t.Fatalf("renewal of the same token and one late append expected: late=%v %q", late, f.j.all())
				}
			} else if f.j.count("renew:") != 0 || late != 0 {
				t.Fatalf("lease off must never renew: %q", f.j.all())
			}
			if f.tokens.token("a") != token || f.j.count("begin:") != 1 {
				t.Fatalf("the token must be unchanged and held: %q", f.j.all())
			}
		})
	}
}

// With the lease serving, a failed renewal keeps the window uncommitted; at the tail it is
// held with its token rather than committed under a lapsed lease.
func TestServingRenewalFailureHoldsTheWindow(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.tokens.lease = tokenLease{Active: true, Serving: true, Duration: time.Hour}
	clock := &fakeClock{now: time.Unix(1_765_400_000, 0)}
	c := f.session(newMetrics())
	c.now = clock.Now
	c.closing = func() bool { return true }
	if err := c.audio(t.Context(), pushd.CustodyRun{ConversationID: "a", PCM: seconds(1)}); err != nil {
		t.Fatal(err)
	}
	clock.advance(time.Hour)
	f.tokens.setFail("renew", 100)
	c.tail(t.Context())
	if f.j.count("commit:") != 0 || !c.failed["a"] || len(c.outstanding()) != 1 {
		t.Fatalf("the window must be held, not committed: %q", f.j.all())
	}
}

// A legacy opcode-104 reply is sent only after its close notice committed the open window:
// pusher.py commits the window and marks the close before starting the finalizer. An
// external notice sends nothing and still releases the producer after the socket ends.
func TestProcessCloseCommitsTheWindowBeforeTheLegacyReply(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	gate, started := make(chan struct{}), make(chan struct{}, 1)
	f.writer.block, f.writer.started = gate, started
	h := startHarness(t, testConfig(), privateCloudSinks(f))
	ws := h.dial(t, "uid=u&sample_rate=16000")
	send(t, ws, frameOf(pushd.OpConversationID, "a"))
	send(t, ws, audioFrame(0, seconds(1)))
	send(t, ws, frameOf(pushd.OpProcess, `{"conversation_id":"a","finalization_job_id":"j","dispatch_generation":1}`))
	<-started
	early, cancel := context.WithTimeout(t.Context(), 200*time.Millisecond)
	_, _, err := ws.Read(early)
	cancel()
	if err == nil {
		t.Fatal("the legacy reply arrived before its window committed")
	}
	// A timed-out read closes a coder/websocket connection, so continue on a new socket.
	close(gate)
	eventually(t, "first socket closed", func() bool { return h.srv.sessions() == 0 })
	if f.j.index("commit:a") < 0 {
		t.Fatalf("the window must commit: %q", f.j.all())
	}

	g := newCustodyFixture()
	h2 := startHarness(t, testConfig(), privateCloudSinks(g))
	ws2 := h2.dial(t, "uid=u&sample_rate=16000")
	send(t, ws2, frameOf(pushd.OpConversationID, "a"))
	send(t, ws2, audioFrame(0, seconds(1)))
	send(t, ws2, frameOf(pushd.OpProcess, `{"conversation_id":"a","finalization_job_id":"j","dispatch_generation":1}`))
	if reply := readOne(t, ws2); len(reply) < 4 || reply[0] != byte(pushd.OpFinalizationResult) {
		t.Fatalf("reply = %q", reply)
	}
	requireOrder(t, g.j, "begin:a:", "commit:a")
	send(t, ws2, frameOf(pushd.OpConversationID, "b"))
	send(t, ws2, audioFrame(1, seconds(1)))
	send(t, ws2, frameOf(pushd.OpProcess, `{"conversation_id":"b","finalization_route":"external"}`))
	eventually(t, "external notice committed b", func() bool { return g.j.index("commit:b") >= 0 })
	hangUp(t, ws2)
	eventually(t, "both released", func() bool { return g.j.count("seal:") == 2 })
	requireOrder(t, g.j, "commit:b", "clear:b:", "seal:b")
}

// A deleting owner fences the socket: it closes 1011, nothing more is stored, and its
// tokens are neither cleared, sealed nor abandoned, because the deletion executor owns the
// rows.
func TestOwnerFenceLatchesTheSocketWithoutTouchingTokens(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.writer.errs = []error{docstore.ErrOwnerDeleting}
	h := startHarness(t, testConfig(), privateCloudSinks(f))
	ws := h.dial(t, "uid=u&sample_rate=16000")
	send(t, ws, frameOf(pushd.OpConversationID, "a"))
	send(t, ws, audioFrame(0, seconds(60)))
	if _, code := readUntilClose(t, ws); code != pushd.CloseInternal {
		t.Fatalf("close = %d, want 1011", code)
	}
	eventually(t, "socket closed", func() bool { return h.srv.sessions() == 0 })
	if err := h.srv.drains.shutdown(t.Context(), time.Second); err != nil {
		t.Fatal(err)
	}
	for _, op := range []string{"clear:", "seal:", "abandon:", "mark_failed:"} {
		if f.j.count(op) != 0 {
			t.Fatalf("a fenced socket must not touch tokens: %q", f.j.all())
		}
	}
	if f.j.count("commit:") != 1 || value(h.m.custodyDrains.WithLabelValues("fenced")) != 1 {
		t.Fatalf("journal = %q", f.j.all())
	}
}

// A conversation tombstoned during an upload drops its window and its later audio, while the
// socket stays open for other conversations.
func TestDeletedConversationDropsItsLaterWindows(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.writer.errs = []error{pushdcustody.ErrDeleted}
	c := f.session(newMetrics())
	if err := c.audio(t.Context(), pushd.CustodyRun{ConversationID: "a", PCM: seconds(60)}); err != nil {
		t.Fatalf("a tombstone is not a socket failure: %v", err)
	}
	if err := c.audio(t.Context(), pushd.CustodyRun{ConversationID: "a", PCM: seconds(60)}); err != nil {
		t.Fatal(err)
	}
	if err := c.switchConversation(t.Context(), pushd.ConversationSwitch{From: "a", To: "b"}); err != nil {
		t.Fatal(err)
	}
	if err := c.audio(t.Context(), pushd.CustodyRun{ConversationID: "b", PCM: seconds(60)}); err != nil {
		t.Fatal(err)
	}
	if got := f.j.all(); f.j.count("commit:a") != 1 || f.j.count("append:a") != 1 || f.j.count("commit:b") != 1 {
		t.Fatalf("journal = %q", got)
	}
}

// listen's audio_custody=1 receives a byte-identical opcode 203 for each committed window.
func TestAudioCustodyOptInReceivesEachReceipt(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	h := startHarness(t, testConfig(), privateCloudSinks(f))
	ws := h.dial(t, "uid=u&sample_rate=16000&audio_custody=1")
	send(t, ws, frameOf(pushd.OpConversationID, "a"))
	send(t, ws, audioFrame(0, seconds(60)))
	got := readOne(t, ws)
	if len(got) < 4 || got[0] != byte(pushd.OpAudioCustodyAck) || !strings.Contains(string(got), `"audio_custody"`) {
		t.Fatalf("203 = %q", got)
	}
	if err := ws.Close(websocket.StatusNormalClosure, ""); err != nil {
		t.Logf("close: %v", err)
	}
}

// Past maxRetainedDrains a closed socket is not retained: its settled tokens are abandoned
// at once, as Python's on_capacity does, instead of evicting a running drain.
func TestDrainRegistryAbandonsWhatItCannotRetain(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.tokens.setBlock("seal", make(chan struct{})) // retained drains never finish
	m := newMetrics()
	r := newDrainRegistry(m, f.session(m).log)
	sessions := make([]*custodySession, 0, maxRetainedDrains+1)
	for i := range maxRetainedDrains + 1 {
		c := f.session(m)
		c.minted["c"] = newCustodyToken()
		c.closeRequests = []string{"c"}
		if i == maxRetainedDrains {
			c.minted = map[string]string{"overflow": "overflow-token"}
			c.closeRequests = []string{"overflow"}
		}
		sessions = append(sessions, c)
	}
	for _, c := range sessions[:maxRetainedDrains] {
		r.handoff(t.Context(), c)
	}
	eventually(t, "retained", func() bool { return value(m.custodyDrainsRetained) == maxRetainedDrains })
	r.handoff(t.Context(), sessions[maxRetainedDrains])
	eventually(t, "overflow abandoned", func() bool { return f.tokens.wasAbandoned("overflow-token") })
	if value(m.custodyDrains.WithLabelValues("capacity")) != 1 || f.j.count("clear:overflow") != 0 {
		t.Fatalf("journal = %q", f.j.all())
	}
}

// Projection debt (D1, L3's marker): each committed window's conversation is marked after
// the commit, unlinked audio owes none, a failed marker stays owed, and the drain writes it
// before the conversation's producer is released.
func TestCommittedWindowsOweProjectionDebtUntilMarked(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.debt.fail = 1
	m := newMetrics()
	c := f.session(m)
	ctx := t.Context()
	if err := c.audio(ctx, pushd.CustodyRun{PCM: seconds(60)}); err != nil { // unlinked
		t.Fatal(err)
	}
	if err := c.switchConversation(ctx, pushd.ConversationSwitch{To: "a"}); err != nil {
		t.Fatal(err)
	}
	if err := c.audio(ctx, pushd.CustodyRun{ConversationID: "a", PCM: seconds(60)}); err != nil {
		t.Fatal(err)
	}
	if !c.owed["a"] || f.j.count("mark:") != 0 || f.j.count("mark_error") != 1 {
		t.Fatalf("a failed marker stays owed: %q", f.j.all())
	}
	c.tail(ctx)
	c.drain(ctx)
	token := tokenOf(t, f.j, "a")
	requireOrder(t, f.j, "commit:a", "mark_error", "mark:a", "clear:a:"+token, "seal:a")
	if f.j.count("mark:") != 1 || len(c.owed) != 0 || value(m.custodyDebt.WithLabelValues("marked")) != 1 {
		t.Fatalf("one marker for a, none for unlinked audio: %q", f.j.all())
	}
}

// A window that fails its seal (F4) is not custody: it never reaches the writer, it is
// counted refused, and its conversation's recording is marked failed with the token held.
func TestAWindowThatFailsItsSealNeverReachesTheWriter(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	m := newMetrics()
	p := f.ports()
	c := newCustodySession("u", false, p, p.windows(16000, "bad/root", false), m, f.session(m).log)
	if err := c.switchConversation(t.Context(), pushd.ConversationSwitch{To: "a"}); err != nil {
		t.Fatal(err)
	}
	if err := c.audio(t.Context(), pushd.CustodyRun{ConversationID: "a", PCM: seconds(60)}); err != nil {
		t.Fatal(err)
	}
	if f.j.count("commit:") != 0 || value(m.custodyWindows.WithLabelValues("refused")) != 1 || !c.failed["a"] {
		t.Fatalf("an unsealable window must be refused before storage: %q", f.j.all())
	}
	requireOrder(t, f.j, "begin:a:", "append:a", "mark_failed:a")
}

// A deleting owner refuses the debt marker as it refuses a commit: the socket latches fenced,
// writes nothing more, and leaves its tokens to the deletion executor. Python's mark_many has
// no fence and would write the marker.
func TestDebtMarkerRefusedForADeletingOwnerFencesTheSocket(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.debt.err = docstore.ErrOwnerDeleting
	m := newMetrics()
	c := f.session(m)
	if err := c.switchConversation(t.Context(), pushd.ConversationSwitch{To: "a"}); err != nil {
		t.Fatal(err)
	}
	if err := c.audio(t.Context(), pushd.CustodyRun{ConversationID: "a", PCM: seconds(60)}); err != nil {
		t.Fatal(err)
	}
	c.tail(t.Context())
	c.drain(t.Context())
	if !c.fenced || len(c.owed) != 0 || value(m.custodyDebt.WithLabelValues("fenced")) != 1 {
		t.Fatalf("a deleting owner fences the socket: %q", f.j.all())
	}
	for _, op := range []string{"mark:", "clear:", "seal:"} {
		if f.j.count(op) != 0 {
			t.Fatalf("a fenced socket writes nothing more: %q", f.j.all())
		}
	}
}
