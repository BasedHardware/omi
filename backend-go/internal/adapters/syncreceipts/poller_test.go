package syncreceipts

import (
	"context"
	"fmt"
	"strings"
	"testing"
	"time"
)

// stepClock fires After only when the test sends a tick.
type stepClock struct{ tick chan time.Time }

func (stepClock) Now() time.Time                         { return time.Time{} }
func (c stepClock) After(time.Duration) <-chan time.Time { return c.tick }

func handle(n int) string { return fmt.Sprintf("bp_go_%064x", n) }

// One read per tick for every waiter, nothing while idle, and each waiter gets only its
// own finished handles.
func TestPollerBatchesEveryWaiterIntoOneReadPerTick(t *testing.T) {
	reads := make(chan []Session)
	finished := make(chan []Session)
	clock := stepClock{tick: make(chan time.Time)}
	p := NewPoller(func(_ context.Context, waited []Session) ([]Session, error) {
		reads <- waited
		return <-finished, nil
	}, clock)
	ctx, cancel := context.WithCancel(t.Context())
	done := make(chan struct{})
	go func() { p.Run(ctx); close(done) }()
	defer func() { cancel(); <-done }()

	const waiters = 250
	ready := make([]<-chan []string, waiters)
	stops := make([]func(), waiters)
	for i := range waiters {
		// Two waits of one owner may name the same handle: it is read once.
		ready[i], stops[i] = p.watch(fmt.Sprintf("owner-%d", i/2), []string{handle(i / 2)})
	}
	waited := <-reads
	// The first read may start before every watch registered; the next tick reads them all.
	finished <- nil
	if len(waited) < waiters/2 {
		clock.tick <- time.Time{}
		waited = <-reads
		finished <- nil
	}
	if len(waited) != waiters/2 {
		t.Fatalf("one read names %d sessions, want %d", len(waited), waiters/2)
	}
	clock.tick <- time.Time{}
	if got := <-reads; len(got) != waiters/2 {
		t.Fatalf("second tick read %d", len(got))
	}
	finished <- []Session{{"owner-3", handle(3)}, {"owner-4", handle(3)}}
	for _, i := range []int{6, 7} {
		select {
		case ids := <-ready[i]:
			if strings.Join(ids, ",") != handle(3) {
				t.Fatalf("waiter %d woke with %v", i, ids)
			}
		case <-time.After(5 * time.Second):
			t.Fatalf("waiter %d missed its session", i)
		}
	}
	for i := range waiters {
		select {
		case ids := <-ready[i]:
			t.Fatalf("waiter %d woke with another owner's session %v", i, ids)
		default:
		}
	}
	for _, stop := range stops {
		stop()
	}
	// The poller is idle: a tick ends the sleep and nothing is read again.
	clock.tick <- time.Time{}
	select {
	case got := <-reads:
		t.Fatalf("idle poller read %v", got)
	case <-time.After(100 * time.Millisecond):
	}
	// A new wait wakes it at once.
	_, stop := p.watch("owner-x", []string{handle(9)})
	defer stop()
	if got := <-reads; len(got) != 1 {
		t.Fatalf("woken read %v", got)
	}
	finished <- nil
}
