package main

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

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

func TestProjectionDebtPrecedesCustodyAck(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	c := f.session(newMetrics())
	timed := &timedMarker{projectionDebt: c.debt}
	c.debt = timed
	c.ack = func(context.Context, pushd.Receipt) error {
		f.j.add("ack")
		return nil
	}
	if err := c.audio(t.Context(), pushd.CustodyRun{ConversationID: "a", PCM: seconds(60)}); err != nil {
		t.Fatal(err)
	}
	requireOrder(t, f.j, "commit:a", "mark:a", "ack")
	if timed.remaining < 29*time.Second || timed.remaining > 30*time.Second {
		t.Fatalf("203 marker deadline = %v", timed.remaining)
	}
}

func TestProjectionDebtFailureWithholdsAckAndProducerRelease(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.debt.fail = 100
	c := f.session(newMetrics())
	c.ack = func(context.Context, pushd.Receipt) error {
		t.Fatal("acknowledged audio without a durable marker")
		return nil
	}
	clock := &fakeClock{now: time.Unix(1_765_400_000, 0)}
	c.now = clock.Now
	ctx := t.Context()
	if err := c.switchConversation(ctx, pushd.ConversationSwitch{To: "a"}); err != nil {
		t.Fatal(err)
	}
	if err := c.audio(ctx, pushd.CustodyRun{ConversationID: "a", PCM: seconds(60)}); !errors.Is(err, errCustodyAck) {
		t.Fatalf("expected withheld ack, got %v", err)
	}
	c.tail(ctx)
	for range 3 {
		if c.finish(ctx, "a") || !c.owed["a"] || f.j.count("clear:") != 0 || f.j.count("seal:") != 0 {
			t.Fatalf("debt must keep producer pending: %q", f.j.all())
		}
		clock.advance(closeRetryMax)
	}
	f.debt.fail = 0
	c.drain(ctx)
	requireOrder(t, f.j, "commit:a", "mark_error", "mark:a", "clear:a:"+tokenOf(t, f.j, "a"), "seal:a")
	if f.j.count("commit:") != 1 || c.owed["a"] {
		t.Fatalf("retry only the marker: %q", f.j.all())
	}
}

// A deleting owner that first refuses the drain's marker fences the socket there too: the
// drain releases and seals nothing.
func TestDrainMarkerRefusedForADeletingOwnerReleasesNothing(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.debt.fail = 100
	c := f.session(newMetrics())
	ctx := t.Context()
	if err := c.switchConversation(ctx, pushd.ConversationSwitch{To: "a"}); err != nil {
		t.Fatal(err)
	}
	if err := c.audio(ctx, pushd.CustodyRun{ConversationID: "a", PCM: seconds(60)}); err != nil {
		t.Fatal(err)
	}
	c.tail(ctx)
	f.debt.err = docstore.ErrOwnerDeleting
	if !c.finish(ctx, "a") || !c.fenced || f.j.count("clear:") != 0 || f.j.count("seal:") != 0 {
		t.Fatalf("a fenced drain releases nothing: %q", f.j.all())
	}
}

// A window that fails its seal (F4) is not custody: it never reaches the writer, it is
// counted refused, and its conversation's recording is marked failed with the token held.
func TestAWindowThatFailsItsSealNeverReachesTheWriter(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	m := newMetrics()
	p := f.ports()
	c := newCustodySession("u", false, p, p.windows(16000, "bad/root", false, false), m, f.session(m).log)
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
