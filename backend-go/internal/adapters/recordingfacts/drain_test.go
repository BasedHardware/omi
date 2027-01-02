package recordingfacts

import (
	"context"
	"errors"
	"fmt"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestOnlyOwnerFacts(t *testing.T) {
	d := Drain{}
	for _, name := range []string{"recording_facts/id", "users/u/recording_facts/id/more/child", "users/u/unrelated/id"} {
		if err := d.apply(t.Context(), docstore.ScanRow{Path: name, UpdateTime: time.Now()}); !errors.Is(err, docstore.ErrPath) {
			t.Fatalf("accepted foreign path %v", err)
		}
	}
}

func TestRunTenantGroupsBoundsConcurrencyAndPreservesPerTenantOrder(t *testing.T) {
	var page []docstore.ScanRow
	for u := range 12 {
		for seq := range 4 {
			page = append(page, docstore.ScanRow{
				Path: fmt.Sprintf("users/u%02d/recording_facts/f%02d", u, seq),
			})
		}
	}
	var (
		inflight    atomic.Int32
		maxInflight atomic.Int32
		reached     atomic.Bool
		gate        = make(chan struct{})
		mu          sync.Mutex
		seen        = make(map[string][]string)
	)
	err := runTenantGroups(t.Context(), page, 4, func(_ context.Context, row docstore.ScanRow) error {
		cur := inflight.Add(1)
		for {
			prev := maxInflight.Load()
			if cur <= prev || maxInflight.CompareAndSwap(prev, cur) {
				break
			}
		}
		if cur == 4 && reached.CompareAndSwap(false, true) {
			close(gate)
		}
		<-gate
		inflight.Add(-1)

		var uid, fid string
		if _, scanErr := fmt.Sscanf(row.Path, "users/%3s/recording_facts/%3s", &uid, &fid); scanErr != nil {
			return scanErr
		}
		mu.Lock()
		seen[uid] = append(seen[uid], fid)
		mu.Unlock()
		return nil
	})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if got := maxInflight.Load(); got < 2 || got > 4 {
		t.Fatalf("expected bounded concurrency in [2,4], got %d", got)
	}
	if len(seen) != 12 {
		t.Fatalf("expected 12 tenants, got %d", len(seen))
	}
	for uid, fids := range seen {
		want := []string{"f00", "f01", "f02", "f03"}
		if len(fids) != len(want) {
			t.Fatalf("tenant %s saw %v, want %v", uid, fids, want)
		}
		for i := range want {
			if fids[i] != want[i] {
				t.Fatalf("tenant %s out of order: got %v, want %v", uid, fids, want)
			}
		}
	}
}

func TestRunTenantGroupsPropagatesErrorWithoutSkippingSiblings(t *testing.T) {
	sentinel := errors.New("tenant refused")
	page := []docstore.ScanRow{
		{Path: "users/a/recording_facts/f1"},
		{Path: "users/b/recording_facts/f1"},
		{Path: "recording_facts/foreign"},
	}
	var count atomic.Int32
	err := runTenantGroups(t.Context(), page, 3, func(_ context.Context, row docstore.ScanRow) error {
		count.Add(1)
		if row.Path == "recording_facts/foreign" {
			return sentinel
		}
		return nil
	})
	if !errors.Is(err, sentinel) {
		t.Fatalf("expected sentinel error, got %v", err)
	}
	if got := count.Load(); got != 3 {
		t.Fatalf("expected all 3 rows visited, got %d", got)
	}
}

func TestRunTenantGroupsSingleWorkerProcessesAllTenants(t *testing.T) {
	page := []docstore.ScanRow{
		{Path: "users/a/recording_facts/f1"},
		{Path: "users/b/recording_facts/f1"},
		{Path: "users/c/recording_facts/f1"},
	}
	var count atomic.Int32
	if err := runTenantGroups(t.Context(), page, 1, func(_ context.Context, _ docstore.ScanRow) error {
		count.Add(1)
		return nil
	}); err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if got := count.Load(); got != 3 {
		t.Fatalf("expected 3 rows with 1 worker, got %d", got)
	}
}
