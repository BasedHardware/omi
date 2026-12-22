package edge

import (
	"context"
	"errors"
	"sync"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// countedTrends counts reads. Each takes a second, so concurrent callers overlap it.
type countedTrends struct {
	reads atomic.Int64
	fail  atomic.Bool
}

func (s *countedTrends) Categories(context.Context, apix.Call) ([]rules.TrendCategory, error) {
	s.reads.Add(1)
	<-clock.System{}.After(time.Second)
	if s.fail.Load() {
		return nil, errStore
	}
	return []rules.TrendCategory{{ID: "cat-1", Category: "ceo"}}, nil
}

func (*countedTrends) Topics(context.Context, apix.Call, string) ([]rules.TrendTopic, error) {
	return []rules.TrendTopic{{ID: "t1", Topic: "Tim Cook", Memories: 1}}, nil
}

// trendsRoute returns one mounted trends route: callers of get share its unit. The clock is
// the test bubble's.
func trendsRoute(t *testing.T, store TrendStore) (get func(context.Context) error) {
	t.Helper()
	r := newRig(t)
	r.ports.Trends, r.ports.Clock = store, clock.System{}
	route := r.route("GET", "/v1/trends")
	call := apitest.CallForTest(t, "")
	return func(ctx context.Context) error {
		out, err := route.Handle(ctx, call, apix.Input{})
		if err == nil && marshal(t, out.Body) != `[{"id":"cat-1","category":"ceo","topics":[{"id":"t1","topic":"Tim Cook","memories_count":1}]}]` {
			t.Errorf("trends = %s", marshal(t, out.Body))
		}
		return err
	}
}

func TestTrendsServesOneAnswerForSixtySeconds(t *testing.T) {
	t.Parallel()
	synctest.Test(t, func(t *testing.T) {
		store := &countedTrends{}
		get := trendsRoute(t, store)
		for _, step := range []struct {
			wait time.Duration
			want int64
		}{{0, 1}, {59 * time.Second, 1}, {time.Second, 2}, {0, 2}} {
			<-clock.System{}.After(step.wait)
			if err := get(t.Context()); err != nil {
				t.Fatal(err)
			}
			if got := store.reads.Load(); got != step.want {
				t.Fatalf("after another %s: %d reads, want %d", step.wait, got, step.want)
			}
		}
	})
}

func TestConcurrentTrendsCallersShareOneRead(t *testing.T) {
	t.Parallel()
	synctest.Test(t, func(t *testing.T) {
		store := &countedTrends{}
		get := trendsRoute(t, store)
		var callers sync.WaitGroup
		for range 20 {
			callers.Go(func() {
				if err := get(t.Context()); err != nil {
					t.Error(err)
				}
			})
		}
		callers.Wait()
		if got := store.reads.Load(); got != 1 {
			t.Fatalf("20 callers made %d reads, want 1", got)
		}
	})
}

func TestAFailedTrendsReadIsNotKept(t *testing.T) {
	t.Parallel()
	synctest.Test(t, func(t *testing.T) {
		store := &countedTrends{}
		get := trendsRoute(t, store)
		store.fail.Store(true)
		if refused, ok := errors.AsType[*apix.Error](get(t.Context())); !ok || refused.Reason != ReasonTrendsUnreadable {
			t.Fatalf("a failed read = %v", refused)
		}
		store.fail.Store(false)
		if err := get(t.Context()); err != nil {
			t.Fatalf("the caller after a failed read: %v", err)
		}
	})
}

func TestATrendsCallerWhoseRequestEndsStopsWaiting(t *testing.T) {
	t.Parallel()
	synctest.Test(t, func(t *testing.T) {
		store := &countedTrends{}
		get := trendsRoute(t, store)
		var first sync.WaitGroup
		first.Go(func() {
			if err := get(t.Context()); err != nil {
				t.Error(err)
			}
		})
		synctest.Wait()
		ended, cancel := context.WithCancel(t.Context())
		cancel()
		if err := get(ended); err == nil {
			t.Error("a caller whose request ended was answered")
		}
		first.Wait()
		if got := store.reads.Load(); got != 1 {
			t.Errorf("%d reads, want 1", got)
		}
	})
}
