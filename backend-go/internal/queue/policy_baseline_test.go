package queue

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

func TestFinalizationUsesStoreLeaseBackoffAndCap(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	// Pin the shipped workerd defaults from cmd/workerd/config.go.
	cfg := testConfig()
	cfg.Lease, cfg.Backoff, cfg.MaxAttempts = time.Minute, time.Second, 5
	kinds := []Kind{{Name: finalizationKind, Formats: []int{2}, Steps: []string{"load"}}}
	s := openStore(t, pgtest.New(t), cfg, kinds)
	n := NewJob{Key: "finalize", Tenant: "tenant", Kind: finalizationKind, Format: 2, Step: "load"}
	enqueue(t, ctx, s, n)
	r := claim(t, ctx, s)
	var seconds float64
	err := s.pool.QueryRow(ctx, `SELECT extract(epoch FROM lease_until-updated_at)::float8
FROM queue_jobs WHERE job_key=$1`, n.Key).Scan(&seconds)
	if err != nil || seconds < 59 || seconds > 60 {
		t.Fatalf("finalization lease = %v seconds, error = %v", seconds, err)
	}
	budget := r.budget()
	if budget.MaxAttempts != 5 || r.FinalAttempt() {
		t.Fatalf("finalization attempt budget = %+v", budget)
	}
	for _, tc := range []struct {
		attempt int
		want    time.Duration
	}{{1, time.Second}, {5, 16 * time.Second}, {6, 30 * time.Second}, {7, 30 * time.Second}} {
		claim := &Run{store: s, job: Job{Kind: finalizationKind, Attempts: tc.attempt}}
		if got := claim.backoff(); got != tc.want {
			t.Errorf("attempt %d backoff = %v, want %v", tc.attempt, got, tc.want)
		}
	}
}
