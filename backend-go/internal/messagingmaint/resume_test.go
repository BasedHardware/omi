package messagingmaint_test

import (
	"fmt"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// stuck returns n expired proofs that every run keeps, older than any other row of the test.
func stuck(n int, age func(i int) time.Duration) []row {
	rows := make([]row, 0, n)
	for i := range n {
		rows = append(rows, proof(fmt.Sprintf("a-%05d", i), "uid-test-a", age(i)).answering(messagingmaint.KeptOwnerDeleting))
	}
	return rows
}

func TestAKeptPrefixPastTheExamineBudgetDoesNotStarveLaterTicks(t *testing.T) {
	t.Parallel()
	for name, age := range map[string]func(int) time.Duration{
		"distinct times": func(i int) time.Duration { return 100*time.Hour - time.Duration(i)*time.Second },
		"one time":       func(int) time.Duration { return 100 * time.Hour },
		"pairs":          func(i int) time.Duration { return 100*time.Hour - time.Duration(i/2)*time.Second },
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			const prefix = 2201
			b := open(t, newMemory(append(stuck(prefix, age), proof("z-tail-1", "uid-test-b", time.Hour), proof("z-tail-2", "uid-test-b", time.Minute))...), 100, 1000)
			b.Start(map[string]queue.Handler{messagingmaint.Kind: b.service})
			// Each tick looks only at rows the tick before did not reach, then the walk wraps.
			for hour, want := range []messagingmaint.Tally{
				{Examined: 1000}, {Examined: 1000}, {Examined: 203, Removed: 2, Exhausted: true}, {Examined: 1000},
			} {
				job, receipt := b.tick(t, hour)
				succeeded(t, job)
				got := receipt.Passes[messagingmaint.PassProofs]
				if got.Examined != want.Examined || got.Removed != want.Removed || got.Exhausted != want.Exhausted {
					t.Fatalf("tick %d proofs = %+v, want %+v", hour, got, want)
				}
				if position, kept := receipt.Positions[messagingmaint.PassProofs]; kept == want.Exhausted {
					t.Fatalf("tick %d position = %+v, want one only while rows are left", hour, position)
				}
			}
			if left := b.store.paths(); len(left) != prefix || slices.Contains(left, "channel_link_proofs/z-tail-1") {
				t.Fatalf("%d rows left, want only the %d kept ones", len(left), prefix)
			}
		})
	}
}

// A failed or missed hour must not send the next run back to the start.
func TestPositionsSurviveAParkedAndAMissedTick(t *testing.T) {
	t.Parallel()
	rows := append(stuck(4, func(i int) time.Duration { return 100*time.Hour - time.Duration(i)*time.Hour }),
		proof("z-tail", "uid-test-b", time.Hour), inbox("channel_identities/known/inbox/done", time.Hour))
	b := open(t, newMemory(rows...), 2, 4)
	b.store.failures[messagingmaint.PassInbox] = []error{classified{queue.Fail(causeStoreRejected)}, classified{queue.Fail(causeStoreRejected)}}
	b.Start(map[string]queue.Handler{messagingmaint.Kind: b.service})
	job, receipt := b.tick(t, 0)
	if *job.Outcome != queue.TerminalFailure || receipt.Positions[messagingmaint.PassProofs] == (messagingmaint.Position{}) {
		t.Fatalf("outcome %v receipt %+v, want a parked run that kept its proofs position", *job.Outcome, receipt)
	}
	job, receipt = b.tick(t, 3)
	succeeded(t, job)
	if got := receipt.Passes[messagingmaint.PassProofs]; got.Examined != 1 || got.Removed != 1 {
		t.Fatalf("proofs = %+v, want only the row behind the kept ones", got)
	}
	// After a gap longer than the lookback the walk starts over.
	_, receipt = b.tick(t, 28)
	if got := receipt.Passes[messagingmaint.PassProofs]; got.Examined != 4 {
		t.Fatalf("proofs = %+v, want a fresh walk", got)
	}
}
