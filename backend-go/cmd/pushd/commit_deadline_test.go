package main

import (
	"context"
	"testing"
	"testing/synctest"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// stalledWriter is a storage call that hangs until its context ends.
type stalledWriter struct {
	calls   int
	started chan struct{}
}

func (w *stalledWriter) Commit(ctx context.Context, _ string, _ bool, _ pushd.SealedWindow) (pushd.Receipt, error) {
	w.calls++
	close(w.started)
	<-ctx.Done()
	return pushd.Receipt{}, ctx.Err()
}

// A stalled commit ends at its own deadline, although the process context never does. The
// socket then releases custodyMu and the PCM budget, and treats the window as an unknown
// outcome: committed once, never again, its token held.
func TestStalledCommitTimesOutAsAnUnknownOutcome(t *testing.T) {
	t.Parallel()
	synctest.Test(t, func(t *testing.T) {
		f, m := newCustodyFixture(), newMetrics()
		c := f.session(m)
		writer := &stalledWriter{started: make(chan struct{})}
		budget := &pcmBudget{limit: 27 << 20}
		c.writer, c.pcm = writer, budget
		// The close is already recorded, so the failure does not reach for a real socket.
		conn := &connection{
			srv: newServer(testConfig(), privateCloudSinks(f), m, c.log), custody: c, closing: true,
			session: pushd.NewSession(pushd.Params{UID: "u", SampleRate: 16000}, "", false, pushd.Settings{PrivateCloudSync: true}, m),
		}
		defer conn.session.Close()
		conn.session.Handle(pushd.Frame{Op: pushd.OpConversationID, ConversationID: "a"}, time.Now())
		audio, err := pushd.ParseFrame(audioFrame(0, seconds(60)))
		if err != nil {
			t.Fatal(err)
		}

		began := time.Now()
		done := make(chan struct{})
		go func() {
			defer close(done)
			conn.dispatch(context.WithoutCancel(t.Context()), audio)
		}()
		<-writer.started
		budget.mu.Lock()
		used := budget.used
		budget.mu.Unlock()
		if conn.custodyMu.TryLock() || used != int64(len(seconds(60))) || value(m.pcmInflight) != float64(used) {
			t.Fatalf("a running commit holds custodyMu and its PCM: used=%d gauge=%v", used, value(m.pcmInflight))
		}
		<-done
		if took := time.Since(began); took != commitDeadline {
			t.Fatalf("commit returned after %v, want %v", took, commitDeadline)
		}
		if !conn.custodyMu.TryLock() {
			t.Fatal("custodyMu is still held after the deadline")
		}
		defer conn.custodyMu.Unlock()
		if budget.used != 0 || value(m.pcmInflight) != 0 {
			t.Fatalf("PCM budget not released: used=%d gauge=%v", budget.used, value(m.pcmInflight))
		}
		if !c.unresolved || len(c.retained) != 1 || !c.failed["a"] ||
			value(m.custodyWindows.WithLabelValues("unresolved")) != 1 ||
			value(m.audioFailed.WithLabelValues("commit", "other")) != 1 ||
			value(m.prevented.WithLabelValues("commit")) != 1 || value(m.audioCommitted) != 0 {
			t.Fatalf("not accounted as an unknown outcome: unresolved=%t retained=%d failed=%v", c.unresolved, len(c.retained), c.failed)
		}

		// Neither later audio nor the tail may write the window again or release its token.
		if err := c.audio(t.Context(), pushd.CustodyRun{ConversationID: "a", Start: 60, PCM: seconds(60)}); err != nil {
			t.Fatal(err)
		}
		c.tail(t.Context())
		if writer.calls != 1 || f.tokens.token("a") == "" || f.j.count("clear:") != 0 || f.j.count("abandon:") != 0 {
			t.Fatalf("commits=%d journal=%q", writer.calls, f.j.all())
		}
	})
}
