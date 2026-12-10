package queue

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

// A claim that nobody took over keeps its job after its deadline: its writes, its guard and
// its heartbeat are fenced by the claim's token, not by the elapsed time. Without this, one
// tick, save or guard delayed past the deadline (a stalled scheduler or database) ended the
// heartbeat and cost a still-owned handler the work it was holding.
func TestALapsedLeaseStillBelongsToItsUnsupersededClaim(t *testing.T) {
	t.Parallel()
	ctx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
	defer cancel()
	cfg := testConfig()
	cfg.Lease = 500 * time.Millisecond
	s := openStore(t, pgtest.New(t), cfg, testKinds())
	enqueue(t, ctx, s, demo("job", "tenant"))
	r := claim(t, ctx, s)

	// The deadline passes while nobody competes for the job.
	eventually(t, ctx, "the claim's deadline passes", func() bool {
		var expired bool
		if err := s.pool.QueryRow(ctx, "SELECT clock_timestamp() > lease_until FROM queue_jobs WHERE job_key='job'").Scan(&expired); err != nil {
			t.Fatal(err)
		}
		return expired
	})
	if err := r.Save(ctx, "late", []byte("42")); err != nil {
		t.Fatalf("a save by the claim that still owns the job: %v", err)
	}
	if err := r.Guard(ctx, func(context.Context, Guarded) error { return nil }); err != nil {
		t.Fatalf("a guard by the claim that still owns the job: %v", err)
	}
	if err := s.renew(ctx, r.lease); err != nil {
		t.Fatalf("late renewal of a lease nobody took over: %v", err)
	}
	if other, err := tryClaim(ctx, s); other != nil || !errors.Is(err, ErrAbsent) {
		t.Fatalf("a revived lease was claimable: %+v %v", other, err)
	}

	// A takeover still wins: once another claim holds the job, the old token can neither
	// write, guard nor renew.
	due(t, ctx, s, "job")
	claim(t, ctx, s)
	if err := r.Save(ctx, "late", []byte("43")); !errors.Is(err, ErrLease) {
		t.Fatalf("save with a superseded token: %v", err)
	}
	if err := r.Guard(ctx, func(context.Context, Guarded) error { t.Error("stale guard admitted"); return nil }); !errors.Is(err, ErrLease) {
		t.Fatalf("guard with a superseded token: %v", err)
	}
	if err := s.renew(ctx, r.lease); !errors.Is(err, ErrLease) {
		t.Fatalf("renew with a superseded token: %v", err)
	}
}

// A claim whose deadline lapsed still belongs to its replica at drain: the token, not the
// clock, says whether the row is still ours to refund. A superseded token is untouched.
func TestDrainRefundsAnUnsupersededClaimWhoseLeaseLapsed(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("job", "tenant"))
	r := claim(t, ctx, s)
	due(t, ctx, s, "job")

	if refunded, err := s.releaseClaims(ctx, []lease{r.lease}); err != nil || refunded != 1 {
		t.Fatalf("release a lapsed claim nobody took over: refunded %d, %v", refunded, err)
	}
	if j, err := s.Get(ctx, "job"); err != nil || j.State != StateReady || j.Attempts != 0 {
		t.Fatalf("released job: %+v %v", j, err)
	}

	next := claim(t, ctx, s)
	if next.job.Token <= r.lease.token {
		t.Fatal("the second claim must take a new token")
	}
	if refunded, err := s.releaseClaims(ctx, []lease{r.lease}); err != nil || refunded != 0 {
		t.Fatalf("release a superseded claim: refunded %d, %v", refunded, err)
	}
	if j, err := s.Get(ctx, "job"); err != nil || j.State != StateLeased || j.Attempts != 1 {
		t.Fatalf("a superseded release touched the live claim: %+v %v", j, err)
	}
}
