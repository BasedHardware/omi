package queue

import (
	"testing"
	"time"
)

func TestPruneCompletedDeletesOnlyAgedCompletedJobs(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)

	// Seed an aged completed job, a recent completed job, a ready job, and a parked job.
	for _, key := range []string{"aged-done", "recent-done", "still-ready", "still-parked"} {
		enqueue(t, ctx, s, demo(key, "owner"))
	}

	now := time.Now().UTC()
	aged := now.Add(-35 * 24 * time.Hour)
	recent := now.Add(-5 * 24 * time.Hour)

	if _, err := s.pool.Exec(ctx,
		`UPDATE queue_jobs SET state='completed', outcome='success', ready_at=NULL, updated_at=$1 WHERE job_key='aged-done'`,
		aged,
	); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx,
		`UPDATE queue_jobs SET state='completed', outcome='fenced', ready_at=NULL, updated_at=$1 WHERE job_key='recent-done'`,
		recent,
	); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx,
		`UPDATE queue_jobs SET state='parked', outcome='failure', ready_at=NULL, updated_at=$1 WHERE job_key='still-parked'`,
		aged,
	); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx,
		`UPDATE queue_jobs SET updated_at=$1 WHERE job_key='still-ready'`,
		aged,
	); err != nil {
		t.Fatal(err)
	}

	cutoff := now.Add(-DefaultRetention)
	deleted, err := s.PruneCompleted(ctx, cutoff, 100)
	if err != nil {
		t.Fatalf("PruneCompleted: %v", err)
	}
	if deleted != 1 {
		t.Fatalf("deleted = %d, want 1", deleted)
	}

	if _, err := s.Get(ctx, "aged-done"); err == nil {
		t.Fatalf("aged-done should have been pruned")
	}
	for _, kept := range []string{"recent-done", "still-ready", "still-parked"} {
		if _, err := s.Get(ctx, kept); err != nil {
			t.Fatalf("%s must remain untouched: %v", kept, err)
		}
	}
}

func TestPruneCompletedRejectsInvalidArguments(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)

	now := time.Now().UTC()
	validCutoff := now.Add(-DefaultRetention)

	if _, err := s.PruneCompleted(ctx, time.Time{}, 10); err == nil {
		t.Fatalf("expected error for zero cutoff")
	}
	if _, err := s.PruneCompleted(ctx, now, 10); err == nil {
		t.Fatalf("expected error for cutoff at now (violates MinRetention)")
	}
	if _, err := s.PruneCompleted(ctx, now.Add(-6*24*time.Hour), 10); err == nil {
		t.Fatalf("expected error for cutoff newer than 7d MinRetention")
	}
	if _, err := s.PruneCompleted(ctx, validCutoff, 0); err == nil {
		t.Fatalf("expected error for zero limit")
	}
	if _, err := s.PruneCompleted(ctx, validCutoff, -5); err == nil {
		t.Fatalf("expected error for negative limit")
	}
}
