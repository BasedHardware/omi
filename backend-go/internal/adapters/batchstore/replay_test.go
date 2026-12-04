package batchstore

import (
	"context"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type crashBeforeDoneThen struct {
	store  *Store
	result chan<- error
}

func (h crashBeforeDoneThen) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	job, err := batch.DecodeJob(run.Job())
	if err != nil {
		h.result <- err
		return queue.Abort()
	}
	err = run.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		key := batch.UnitKey{OwnerID: job.OwnerID, Epoch: job.Epoch, SegmentID: job.SegmentID}
		request := batch.CommitRequest{Key: key, Receipt: *job.CommitReceipt}
		// Finish two bounded appends to make the owed tail larger than one
		// drain page, then abandon the live queue claim before calling DoneThen.
		for range 2 {
			result, commitErr := h.store.CommitWithStatus(ctx, g, request, rules.NextCommits)
			if commitErr != nil {
				return commitErr
			}
			if !result.RequestCommitted || result.RequestEntry == nil ||
				result.RequestEntry.Unit != key || result.RequestEntry.Sequence != 1 {
				return errors.New("committed triggering unit was absent from the store result")
			}
		}
		return nil
	})
	h.result <- err
	return queue.Abort()
}

func (crashBeforeDoneThen) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}

func TestCommitReplayRecoversEverySuccessorAfterCrash(t *testing.T) {
	t.Parallel()
	s, h := newFixture(t)
	ctx := t.Context()
	owner := batch.Owner{ID: "commit-replay", Epoch: 1}
	a := queue.AdmittingForTest(t, owner.ID)
	must(t, s.SeedOwner(ctx, a, owner, rules.Head{}))
	siblings := make([]rules.AdmissionUnit, drainLimit+3)
	for i := range siblings {
		id := fmt.Sprintf("segment-%03d", i)
		siblings[i] = unit(id, float64(i+1), rules.ResultReady)
		siblings[i].Result = &batch.ResultReceipt{Operation: "op_" + id,
			Object: batch.ObjectRef{URI: "gs://fixture/result-" + id, Generation: 1}, Outcome: rules.Success}
	}
	u, d := staged(owner, "upload", 3, siblings...)
	_, err := s.PrepareUpload(ctx, a, u, d, queue.NewJob{})
	must(t, err)
	jobs := make([]queue.NewJob, 0, len(d.Units))
	for _, item := range d.Units {
		jobs = append(jobs, stageJob(t, h, item, batch.KindCommit))
	}
	must(t, s.Activate(ctx, a, receipt(u, d), jobs))
	trigger := jobs[0]

	// The replay of this one claim must recover the other units' successors.
	// Delay the sibling commit claims so they cannot independently recover them.
	_, err = s.pool.Exec(ctx, `UPDATE queue_jobs SET ready_at=clock_timestamp()+interval '1 hour'
        WHERE uid=$1 AND job_key<>$2`, owner.ID, trigger.Key)
	must(t, err)
	crashed := make(chan error, 1)
	worker := h.Start(map[string]queue.Handler{trigger.Kind: crashBeforeDoneThen{s, crashed}})
	deadline, cancel := context.WithTimeout(ctx, 8*time.Second)
	defer cancel()
	select {
	case crashErr := <-crashed:
		must(t, crashErr)
	case <-deadline.Done():
		t.Fatal("first worker never reached the crash boundary")
	}
	worker.Stop()

	var seq int64
	must(t, s.pool.QueryRow(ctx, "SELECT log_sequence FROM batch_owners WHERE uid=$1 AND engine_epoch=$2",
		owner.ID, owner.Epoch).Scan(&seq))
	if seq != int64(len(siblings)) {
		t.Fatalf("crash preceded a durable append: log sequence %d", seq)
	}
	var successors int
	must(t, s.pool.QueryRow(ctx, "SELECT count(*) FROM queue_jobs WHERE uid=$1 AND kind=$2",
		owner.ID, batch.KindProject).Scan(&successors))
	if successors != 0 {
		t.Fatalf("first worker enqueued %d successors before the crash", successors)
	}

	// Reclaim the abandoned claim on the queue's database clock.
	_, err = s.pool.Exec(ctx, `UPDATE queue_jobs SET ready_at=clock_timestamp()-interval '1 second',
        lease_until=clock_timestamp()-interval '1 second' WHERE uid=$1 AND job_key=$2 AND state='leased'`,
		owner.ID, trigger.Key)
	must(t, err)
	h.Start(map[string]queue.Handler{trigger.Kind: batch.CommitHandler{Store: s, Clock: clock.System{}}})
	settled := h.Settled(trigger.Key)
	if settled.Attempts < 2 || settled.Outcome == nil || *settled.Outcome != queue.TerminalSuccess {
		t.Fatalf("trigger did not settle after reclaim: %+v", settled)
	}
	for i, item := range d.Units {
		next, err := batch.NewJob(batch.Job{Kind: batch.KindProject, OwnerID: owner.ID, Epoch: owner.Epoch,
			SegmentID: item.Unit.Key.SegmentID, LogSequence: int64(i + 1)})
		must(t, err)
		got, err := h.Store.Get(ctx, next.Key)
		must(t, err)
		decoded, err := batch.DecodeJob(got)
		must(t, err)
		if decoded.LogSequence != int64(i+1) {
			t.Fatalf("recovered successor has sequence %d, want %d", decoded.LogSequence, i+1)
		}
	}
	var final int64
	must(t, s.pool.QueryRow(ctx, "SELECT log_sequence FROM batch_owners WHERE uid=$1 AND engine_epoch=$2",
		owner.ID, owner.Epoch).Scan(&final))
	if final != seq {
		t.Fatalf("replay appended duplicate rows: log sequence %d, want %d", final, seq)
	}
}
