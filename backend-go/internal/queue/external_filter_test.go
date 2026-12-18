package queue

import (
	"context"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

func TestExternalAudioCeilingPreservesAttempts(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	ceiling := 90*time.Second + 125*time.Millisecond
	long := demo("long", "tenant")
	long.AudioDuration = ceiling + time.Nanosecond
	enqueue(t, ctx, s, long)
	first := leaseExternal(t, ctx, s)
	due(t, ctx, s, first.Key)
	enqueue(t, ctx, s, demo("unmeasured", "tenant"))
	short := demo("at-ceiling", "tenant")
	short.AudioDuration = ceiling
	enqueue(t, ctx, s, short)

	jobs, err := s.LeaseExternalWithOptions(ctx, []string{kindDemo}, 3, ExternalLeaseOptions{MaxAudioSeconds: ceiling.Seconds()})
	if err != nil || len(jobs) != 1 || jobs[0].Key != short.Key || jobs[0].Attempts != 1 {
		t.Fatalf("filtered leases = %+v, err = %v", jobs, err)
	}
	unchanged := assertExternalFilterJob(t, ctx, s, long.Key, StateLeased, first.Attempts)
	if unchanged.Token != first.Token {
		t.Fatalf("over-ceiling job token = %d, want %d", unchanged.Token, first.Token)
	}
	assertExternalFilterJob(t, ctx, s, "unmeasured", StateReady, 0)
}

func TestExternalAudioCeilingKeepsOrderedLaneHead(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	lane := "ordered"
	head := demo("head", "tenant")
	head.OrderKey, head.OrderAt, head.AudioDuration = &lane, time.Unix(1, 0), 2*time.Minute
	enqueue(t, ctx, s, head)
	next := demo("next", "tenant")
	next.OrderKey, next.OrderAt, next.AudioDuration = &lane, time.Unix(2, 0), time.Minute
	enqueue(t, ctx, s, next)
	otherLane := "other"
	other := demo("other", "tenant")
	other.OrderKey, other.OrderAt, other.AudioDuration = &otherLane, time.Unix(1, 0), time.Minute
	enqueue(t, ctx, s, other)

	jobs, err := s.LeaseExternalWithOptions(ctx, []string{kindDemo}, 2, ExternalLeaseOptions{MaxAudioSeconds: 60})
	if err != nil || len(jobs) != 1 || jobs[0].Key != other.Key {
		t.Fatalf("filtered ordered leases = %+v, err = %v", jobs, err)
	}
	assertExternalFilterJob(t, ctx, s, head.Key, StateReady, 0)
	assertExternalFilterJob(t, ctx, s, next.Key, StateReady, 0)
}

func TestExternalAudioCeilingLeavesOtherKindsForTheirWorkers(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	const backfillKind = "backfill"
	kinds := append(testKinds(),
		Kind{Name: backfillKind, Formats: []int{1}, Steps: []string{"start"}},
		Kind{Name: finalizationKind, Formats: []int{2}, Steps: []string{"load"}},
	)
	s := openStore(t, pgtest.New(t), testConfig(), kinds)
	finalization := demo("finalize", "tenant")
	finalization.Kind, finalization.Format, finalization.Step = finalizationKind, 2, "load"
	enqueue(t, ctx, s, finalization)
	backfill := demo("backfill", "tenant")
	backfill.Kind, backfill.AudioDuration = backfillKind, time.Second
	enqueue(t, ctx, s, backfill)
	compute := demo("compute", "tenant")
	compute.AudioDuration = time.Second
	enqueue(t, ctx, s, compute)

	jobs, err := s.LeaseExternalWithOptions(ctx, []string{kindDemo}, 2, ExternalLeaseOptions{MaxAudioSeconds: 1})
	if err != nil || len(jobs) != 1 || jobs[0].Key != compute.Key {
		t.Fatalf("filtered leases = %+v, err = %v", jobs, err)
	}
	assertExternalFilterJob(t, ctx, s, backfill.Key, StateReady, 0)
	assertExternalFilterJob(t, ctx, s, finalization.Key, StateReady, 0)

	run, err := s.claim(ctx, claimRequest{can: s.kinds.pairs([]string{finalizationKind})})
	if err != nil || run.job.Key != finalization.Key || run.job.Attempts != 1 {
		t.Fatalf("ordinary finalization claim = %+v, err = %v", run, err)
	}
	apply(t, run, Done())
	assertExternalFilterJob(t, ctx, s, finalization.Key, StateCompleted, 1)
}

func assertExternalFilterJob(t *testing.T, ctx context.Context, s *Store, key string, state State, attempts int) Job {
	t.Helper()
	job, err := s.Get(ctx, key)
	if err != nil || job.State != state || job.Attempts != attempts {
		t.Fatalf("job %q = %+v, err = %v, want state %s and %d attempts", key, job, err, state, attempts)
	}
	return job
}
