package queue

import (
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

func TestClaimBehindLockedPrefix(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name    string
		ordered bool
		ceiling float64
	}{
		{"plain", false, 0}, {"ordered", true, 0},
		{"filtered", false, 1}, {"filtered_ordered", true, 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			ctx, s := testStore(t)
			for i, key := range []string{"a", "b", "c"} {
				n := demo(key, "tenant")
				n.AudioDuration = time.Second
				if tc.ordered {
					n = inLane(n, key, time.Unix(1, 0))
				}
				enqueue(t, ctx, s, n)
				if tc.ordered && i == 0 {
					next := inLane(demo("a-next", "tenant"), key, time.Unix(2, 0))
					next.AudioDuration = time.Second
					enqueue(t, ctx, s, next)
				}
			}
			// Tie due times so the key fixes the dispatch order.
			if _, err := s.pool.Exec(ctx, "UPDATE queue_jobs SET ready_at=statement_timestamp()"); err != nil {
				t.Fatal(err)
			}
			err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
				tag, err := tx.Exec(ctx, "SELECT job_key FROM queue_jobs WHERE job_key IN ('a','b') FOR UPDATE")
				if err != nil || tag.RowsAffected() != 2 {
					t.Fatalf("lock prefix: %v %v", tag, err)
				}
				jobs, err := s.LeaseExternalWithOptions(ctx, []string{kindDemo}, 2, ExternalLeaseOptions{MaxAudioSeconds: tc.ceiling})
				if err != nil || len(jobs) != 1 || jobs[0].Key != "c" {
					t.Fatalf("want only c while a,b locked, got %+v %v", jobs, err)
				}
				assertExternalFilterJob(t, ctx, s, "c", StateLeased, 1)
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
			for _, key := range []string{"a", "b"} {
				assertExternalFilterJob(t, ctx, s, key, StateReady, 0)
			}
			if first := leaseExternal(t, ctx, s); first.Key != "a" || first.Attempts != 1 {
				t.Fatalf("after unlock: %+v", first)
			}
		})
	}
}
