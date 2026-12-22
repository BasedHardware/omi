package edgestore

import (
	"context"
	"errors"
	"sync"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

var errScan = errors.New("scan failed")

// slowTrends is a trends collection whose category scan takes delay of the bubble's time and,
// like Firestore, ends early when its context does.
type slowTrends struct {
	delay      time.Duration
	reads      atomic.Int64
	failScan   atomic.Bool
	failTopics atomic.Bool
}

func (s *slowTrends) ScanGlobal(ctx context.Context, _ docstore.GroupScan) ([]docstore.ScanRow, error) {
	s.reads.Add(1)
	select {
	case <-clock.System{}.After(s.delay):
	case <-ctx.Done():
		return nil, ctx.Err()
	}
	if s.failScan.Load() {
		return nil, errScan
	}
	return []docstore.ScanRow{
		{Path: "trends/a", Fields: map[string]any{"id": "a", "category": "ceo"}},
		{Path: "trends/b", Fields: map[string]any{"id": "b", "category": "sports"}},
		{Path: "trends/c", Fields: map[string]any{"category": "company"}},
	}, nil
}

func (s *slowTrends) ScanGlobalChildren(context.Context, docstore.Ref, docstore.GroupScan) ([]docstore.ScanRow, error) {
	if s.failTopics.Load() {
		return nil, errScan
	}
	return []docstore.ScanRow{
		{Path: "trends/a/topics/1", Fields: map[string]any{"id": "1", "topic": "Tim Cook", "memory_ids": []any{"m"}}},
		{Path: "trends/a/topics/2", Fields: map[string]any{"id": "2", "topic": "Sam Altman", "memory_ids": []any{"m", "n"}}},
		{Path: "trends/a/topics/3", Fields: map[string]any{"id": "3", "topic": "nobody"}},
	}, nil
}

// trendsBubble runs a test in a bubble with one store whose read takes a second, and a get
// that checks the answer.
func trendsBubble(t *testing.T, run func(t *testing.T, scans *slowTrends, get func(context.Context) error)) {
	t.Helper()
	synctest.Test(t, func(t *testing.T) {
		scans := &slowTrends{delay: time.Second}
		store := NewTrends(scans, scans, clock.System{})
		call := apitest.CallForTest(t, "")
		run(t, scans, func(ctx context.Context) error {
			got, err := store.Trends(ctx, call)
			if err == nil && (len(got) != 1 || got[0].Category.ID != "a" || len(got[0].Topics) != 2 || got[0].Topics[0].Topic != "Sam Altman") {
				t.Errorf("trends = %+v", got)
			}
			return err
		})
	})
}

func TestTrendsReturnsKnownCategoriesWithShapedTopics(t *testing.T) {
	t.Parallel()
	trendsBubble(t, func(t *testing.T, _ *slowTrends, get func(context.Context) error) {
		if err := get(t.Context()); err != nil {
			t.Fatal(err)
		}
	})
}

func TestTrendsServesOneCopyForSixtySeconds(t *testing.T) {
	t.Parallel()
	trendsBubble(t, func(t *testing.T, scans *slowTrends, get func(context.Context) error) {
		for _, step := range []struct {
			wait time.Duration
			want int64
		}{{0, 1}, {59 * time.Second, 1}, {time.Second, 2}, {0, 2}} {
			<-clock.System{}.After(step.wait)
			if err := get(t.Context()); err != nil {
				t.Fatal(err)
			}
			if got := scans.reads.Load(); got != step.want {
				t.Fatalf("after another %s: %d reads, want %d", step.wait, got, step.want)
			}
		}
	})
}

func TestConcurrentTrendsCallersShareOneRead(t *testing.T) {
	t.Parallel()
	trendsBubble(t, func(t *testing.T, scans *slowTrends, get func(context.Context) error) {
		var callers sync.WaitGroup
		for range 20 {
			callers.Go(func() {
				if err := get(t.Context()); err != nil {
					t.Error(err)
				}
			})
		}
		callers.Wait()
		if got := scans.reads.Load(); got != 1 {
			t.Fatalf("20 callers made %d reads, want 1", got)
		}
	})
}

func TestAFailedTrendsReadIsSharedAndNotKept(t *testing.T) {
	t.Parallel()
	for name, fail := range map[string]func(*slowTrends) *atomic.Bool{
		"categories": func(s *slowTrends) *atomic.Bool { return &s.failScan },
		"topics":     func(s *slowTrends) *atomic.Bool { return &s.failTopics },
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			trendsBubble(t, func(t *testing.T, scans *slowTrends, get func(context.Context) error) {
				fail(scans).Store(true)
				var callers sync.WaitGroup
				for range 5 {
					callers.Go(func() {
						if err := get(t.Context()); !errors.Is(err, errScan) {
							t.Errorf("a failed read = %v", err)
						}
					})
				}
				callers.Wait()
				if got := scans.reads.Load(); got != 1 {
					t.Errorf("5 callers made %d reads, want 1", got)
				}
				fail(scans).Store(false)
				if err := get(t.Context()); err != nil {
					t.Errorf("the caller after a failed read: %v", err)
				}
			})
		})
	}
}

func TestTheSharedTrendsReadOutlivesTheRequestThatStartedIt(t *testing.T) {
	t.Parallel()
	trendsBubble(t, func(t *testing.T, scans *slowTrends, get func(context.Context) error) {
		leader, disconnect := context.WithCancel(t.Context())
		var callers sync.WaitGroup
		callers.Go(func() {
			if err := get(leader); !errors.Is(err, context.Canceled) {
				t.Errorf("the disconnected caller = %v", err)
			}
		})
		synctest.Wait()
		callers.Go(func() {
			if err := get(t.Context()); err != nil {
				t.Errorf("the caller still waiting: %v", err)
			}
		})
		synctest.Wait()
		disconnect()
		callers.Wait()
		if got := scans.reads.Load(); got != 1 {
			t.Errorf("%d reads, want 1", got)
		}
	})
}

func TestTheSharedTrendsReadHasItsOwnDeadline(t *testing.T) {
	t.Parallel()
	trendsBubble(t, func(t *testing.T, scans *slowTrends, get func(context.Context) error) {
		scans.delay = time.Hour
		started := clock.System{}.Now()
		if err := get(t.Context()); !errors.Is(err, context.DeadlineExceeded) {
			t.Errorf("a stuck read = %v", err)
		}
		if waited := (clock.System{}).Now().Sub(started); waited != trendsReadTimeout {
			t.Errorf("waited %s, want %s", waited, trendsReadTimeout)
		}
	})
}
