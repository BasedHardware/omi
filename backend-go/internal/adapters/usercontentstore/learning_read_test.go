package usercontentstore

import (
	"context"
	"fmt"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestLearningRefreshBounded(t *testing.T) {
	refresh := make(chan context.Context, 1)
	bench := docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(ctx context.Context) bool {
			if deadline, ok := ctx.Deadline(); ok && time.Until(deadline) <= 5*time.Second {
				select {
				case refresh <- ctx:
				default:
				}
			}
			return false
		},
		Read: func(_, _, _ string, _ int) {}, Write: func(_, _, _ string) {},
	})
	s := New(bench.Store, nil, clock.System{}, nil)
	owner := "uid-test-learning"
	call := apitest.CallForTest(t, owner)
	var rows []record
	for i := range 4 {
		var refs []record
		for j := range 3 {
			id := fmt.Sprintf("item-%d-%d", i, j)
			if _, err := bench.Raw.Doc("users/"+owner+"/memories/"+id).Set(t.Context(), record{"id": id}); err != nil {
				t.Fatal(err)
			}
			refs = append(refs, record{"memory_id": id, "content": "stored"})
		}
		rows = append(rows, record{"memories_learned": refs})
	}
	var active, peak atomic.Int32

	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	// The refresh has its own context. It ends a moment after its parent, so wait for it.
	stopped := sync.OnceFunc(func() {
		select {
		case bounded := <-refresh:
			<-bounded.Done()
		default:
			t.Error("refresh RPC missing five-second deadline")
		}
	})
	s.LegacyLearning = func(_ docstore.TenantReadTx, _, _ string, _ record) (record, bool) {
		n := active.Add(1)
		defer active.Add(-1)
		for old := peak.Load(); old < n; old = peak.Load() {
			if peak.CompareAndSwap(old, n) {
				break
			}
		}
		if n == 4 {
			cancel()
		}
		<-ctx.Done()
		stopped()
		return nil, true
	}
	s.refreshLearning(ctx, call, rows)
	if peak.Load() != 4 || active.Load() != 0 {
		t.Fatalf("peak=%d outstanding=%d", peak.Load(), active.Load())
	}
	for _, row := range rows {
		cards, ok := row["memories_learned"].([]record)
		if !ok || len(cards) != 3 {
			t.Fatal("unfinished refresh changed stored cards")
		}
	}
}
