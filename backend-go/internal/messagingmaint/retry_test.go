package messagingmaint_test

import (
	"slices"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestRetrySharesRemovalAndExaminationBudgets(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name           string
		limit, examine int
		first          row
		removed        int
	}{
		{"removals", 2, 10, proof("a", "owner", 3*time.Hour), 2},
		// The retry continues after the row it kept, and may examine only one more.
		{"examinations", 2, 2, proof("a", "owner", 3*time.Hour).answering(messagingmaint.KeptOwnerDeleting), 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			store := newMemory(tc.first, proof("b", "owner", 2*time.Hour), proof("c", "owner", time.Hour))
			store.failures[messagingmaint.PassProofs] = []error{nil, classified{queue.Retry(causeStoreDown, 0)}}
			job, receipt := open(t, store, tc.limit, tc.examine).run(t)
			succeeded(t, job)
			tally := receipt.Passes[messagingmaint.PassProofs]
			if receipt.Attempts != 2 || tally.Removed != tc.removed || tally.Examined != 2 || tally.Exhausted || len(store.paths()) != 3-tc.removed {
				t.Fatalf("retry: %+v, remaining %v", receipt, store.paths())
			}
		})
	}
}

type advancingClock struct {
	clock.Fixed
	reads atomic.Int32
}

func (c *advancingClock) Now() time.Time {
	return c.T.Add(time.Duration(c.reads.Add(1)-1) * time.Hour)
}

func TestFirstPageRetryKeepsOriginalWindow(t *testing.T) {
	t.Parallel()
	store := newMemory(proof("due", "owner", time.Hour), proof("future", "owner", -time.Minute))
	store.failures[messagingmaint.PassProofs] = []error{classified{queue.Retry(causeStoreDown, 0)}}
	b := open(t, store, 10, 10)
	c := &advancingClock{}
	c.T = testNow
	budget, err := rules.NewBudget(10, 10)
	if err != nil {
		t.Fatal(err)
	}
	b.service, err = messagingmaint.New(b.Store, store, c, messagingmaint.Config{Budget: budget})
	if err != nil {
		t.Fatal(err)
	}
	job, receipt := b.run(t)
	succeeded(t, job)
	if receipt.Attempts != 2 || !receipt.Now.Equal(testNow) || !slices.Equal(store.paths(), []string{"channel_link_proofs/future"}) {
		t.Fatalf("receipt %+v, remaining %v", receipt, store.paths())
	}
}
