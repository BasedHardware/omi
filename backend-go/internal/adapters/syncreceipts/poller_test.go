package syncreceipts

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strings"
	"testing"
	"testing/synctest"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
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

func TestPollerBoundsReadsAndResumesAfterError(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		ctx, cancel := context.WithCancel(t.Context())
		defer cancel()
		reads := make(chan []Session, 8)
		count := 0
		p := NewPoller(func(_ context.Context, batch []Session) ([]Session, error) {
			count++
			reads <- batch
			if count == 2 {
				return batch, errors.New("read failed")
			}
			return batch, nil
		}, clock.System{})
		const limit = 128
		ready := make([]<-chan []string, 2*limit+1)
		for i := range ready {
			ready[i], _ = p.watch("owner", []string{handle(i)})
		}
		go p.Run(ctx)
		synctest.Wait()
		if len(reads) != 2 || len(<-reads) != limit || len(<-reads) != limit {
			t.Fatal("expected two full batches before the error")
		}
		for i, ch := range ready {
			if (len(ch) == 1) != (i < limit) {
				t.Fatalf("incorrect wake for handle %d", i)
			}
		}
		// Neither an old wake nor a new waiter may bypass the error pause.
		_, stop := p.watch("owner", []string{handle(1)})
		defer stop()
		time.Sleep(2*time.Second - time.Millisecond)
		synctest.Wait()
		if len(reads) != 0 {
			t.Fatal("retried before two seconds")
		}
		time.Sleep(time.Millisecond)
		synctest.Wait()
		if len(reads) != 2 || (<-reads)[0].Handle != handle(2*limit) {
			t.Fatal("next tick skipped the unchecked tail")
		}
		if n := len(<-reads); n > limit {
			t.Fatalf("read %d handles at once", n)
		}
		for i, ch := range ready {
			if len(ch) != 1 || !slices.Equal(<-ch, []string{handle(i)}) {
				t.Fatalf("missing or incorrect wake for handle %d", i)
			}
		}
	})
}

func TestPollerTimeoutBackoffAndShutdown(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		ctx, cancel := context.WithCancel(t.Context())
		defer cancel()
		calls := make(chan context.Context, 2)
		count := 0
		p := NewPoller(func(read context.Context, batch []Session) ([]Session, error) {
			count++
			calls <- read
			if count == 7 {
				return nil, nil // reset after hitting the ceiling twice
			}
			<-read.Done()
			return batch, read.Err()
		}, clock.System{})
		ch, stop := p.watch("owner", []string{handle(1)})
		defer stop()
		stopped := make(chan struct{})
		go func() { p.Run(ctx); close(stopped) }()
		for _, seconds := range []int{2, 4, 8, 16, 30, 30} {
			synctest.Wait()
			read := <-calls
			if d, ok := read.Deadline(); !ok || time.Until(d) != 5*time.Second {
				t.Fatal("missing five-second read timeout")
			}
			time.Sleep(5 * time.Second)
			synctest.Wait()
			if read.Err() != context.DeadlineExceeded || len(ch) != 0 {
				t.Fatal("timed-out read woke its waiter or missed its deadline")
			}
			time.Sleep(time.Duration(seconds)*time.Second - time.Millisecond)
			synctest.Wait()
			if len(calls) != 0 {
				t.Fatalf("retry before %d seconds elapsed", seconds)
			}
			time.Sleep(time.Millisecond)
		}
		synctest.Wait()
		<-calls // successful empty result
		time.Sleep(2 * time.Second)
		synctest.Wait()
		cancel()
		<-stopped
		if len(calls) != 1 || (<-calls).Err() != context.Canceled || len(ch) != 0 {
			t.Fatal("backoff did not reset or shutdown missed the active read")
		}
	})
}

func TestPollerSharesDeadlineAcrossBatches(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		start := time.Now()
		var sizes []int
		p := NewPoller(func(ctx context.Context, batch []Session) ([]Session, error) {
			sizes = append(sizes, len(batch))
			select {
			case <-time.After(4 * time.Second):
				return nil, nil
			case <-ctx.Done():
				return nil, ctx.Err()
			}
		}, clock.System{})
		waited := make([]Session, 400)
		for i := range waited {
			waited[i] = Session{"owner", handle(i)}
		}
		next, ok := p.poll(t.Context(), waited, Session{})
		if ok || time.Since(start) != 10*time.Second || !slices.Equal(sizes, []int{128, 128, 128}) || next != waited[384] {
			t.Fatalf("unexpected pass: elapsed %v, sizes %v, resume %v, success %t", time.Since(start), sizes, next, ok)
		}
	})
}
