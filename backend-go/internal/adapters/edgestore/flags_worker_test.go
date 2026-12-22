package edgestore

import (
	"context"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// slowDocs answers like a cold Firestore connection: correct, but later than
// the 500 ms a receipt wake gives its whole callback.
type slowDocs struct {
	delay time.Duration
	reads atomic.Int64
}

func (s *slowDocs) wait(ctx context.Context) error {
	s.reads.Add(1)
	select {
	case <-time.After(s.delay):
		return nil
	case <-ctx.Done():
		return ctx.Err()
	}
}

func (s *slowDocs) ReadGlobal(ctx context.Context, _ docstore.Ref, _ any) (bool, error) {
	return false, s.wait(ctx)
}

func (s *slowDocs) ScanGlobal(ctx context.Context, _ docstore.GroupScan) ([]docstore.ScanRow, error) {
	return nil, s.wait(ctx)
}

// A wake gives the whole snapshot 500 ms (cmd/workerd/session_receipts.go). A store that
// answers in 700 ms, well inside the 3 s read bound, must still load once and keep the
// rules, instead of failing every minute and reporting loaded: false forever.
func TestWorkerSnapshotLoadsStoreSlowerThanTheCallersDeadline(t *testing.T) {
	docs := &slowDocs{delay: 700 * time.Millisecond}
	clk := &manual{now: time.Date(2026, 12, 22, 22, 0, 0, 0, time.UTC)}
	flags := NewFlags(FlagsConfig{Docs: docs}, clk, quiet())

	for range 3 {
		ctx, cancel := context.WithTimeout(t.Context(), 500*time.Millisecond)
		snap := flags.WorkerSnapshot(ctx)
		cancel()
		if snap.Loaded {
			return
		}
		// The next refresh is due after the store poll interval.
		clk.mu.Lock()
		clk.now = clk.now.Add(2 * time.Minute)
		clk.mu.Unlock()
	}
	t.Fatalf("flag store never loaded: %d store reads, each cut at the caller's 500 ms", docs.reads.Load())
}

// The same slow store loads for a caller with no short deadline: the cause is the caller's
// limit, not the store.
func TestSnapshotLoadsStoreSlowerThanHalfASecond(t *testing.T) {
	docs := &slowDocs{delay: 700 * time.Millisecond}
	clk := &manual{now: time.Date(2026, 12, 22, 22, 0, 0, 0, time.UTC)}
	flags := NewFlags(FlagsConfig{Docs: docs}, clk, quiet())
	if snap := flags.WorkerSnapshot(context.WithoutCancel(t.Context())); !snap.Loaded {
		t.Fatal("a 700 ms store did not load inside the 3 s read bound")
	}
}

// Wakes during a refresh must neither wait for it nor start a second one.
func TestWorkerSnapshotNeverWaitsBehindAnotherRefresh(t *testing.T) {
	docs := &slowDocs{delay: 600 * time.Millisecond}
	flags := NewFlags(FlagsConfig{Docs: docs}, &manual{now: time.Date(2026, 12, 22, 22, 0, 0, 0, time.UTC)}, quiet())
	done := make(chan struct{})
	go func() {
		defer close(done)
		flags.WorkerSnapshot(t.Context())
	}()
	for docs.reads.Load() == 0 {
		time.Sleep(time.Millisecond)
	}
	start := time.Now()
	if snap := flags.WorkerSnapshot(t.Context()); snap.Loaded {
		t.Fatal("snapshot loaded while the first refresh was still reading")
	}
	if waited := time.Since(start); waited > 200*time.Millisecond {
		t.Fatalf("a worker call waited %v behind a refresh", waited)
	}
	<-done
}
