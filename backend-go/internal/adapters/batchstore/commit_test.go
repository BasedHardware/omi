package batchstore

import (
	"context"
	"errors"
	"math"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type commitWorker struct {
	s        *Store
	start    chan<- struct{}
	released <-chan struct{}
	active   atomic.Int32
	overlap  atomic.Bool
	failures chan error
}

func (w *commitWorker) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	job, err := batch.DecodeJob(run.Job())
	if err == nil {
		err = run.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
			select {
			case w.start <- struct{}{}:
			case <-ctx.Done():
				return ctx.Err()
			}
			select {
			case <-w.released:
			case <-ctx.Done():
				return ctx.Err()
			}
			key := batch.UnitKey{OwnerID: job.OwnerID, Epoch: job.Epoch, SegmentID: job.SegmentID}
			_, commitErr := w.s.Commit(ctx, g, batch.CommitRequest{Key: key, Receipt: *job.CommitReceipt}, w.decide)
			return commitErr
		})
	}
	if err != nil {
		w.failures <- err
		return queue.Fail(batch.CauseStepFailed)
	}
	return queue.Done()
}

func (w *commitWorker) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}

func (w *commitWorker) decide(input rules.MergeInput) rules.MergeDecision {
	if w.active.Add(1) != 1 {
		w.overlap.Store(true)
	}
	defer w.active.Add(-1)
	decision := rules.MergeDecision{Head: input.Head}
	for _, c := range input.Pending {
		if c.State != rules.ResultReady {
			break
		}
		head := &decision.Head
		pos := c.Unit.Position
		late := head.Watermark != nil && (pos.CaptureAt < head.Watermark.CaptureAt ||
			pos.CaptureAt == head.Watermark.CaptureAt && pos.SegmentID <= head.Watermark.SegmentID)
		decision.Appends = append(decision.Appends, rules.LogEntry{
			Unit: c.Unit.Key, Position: pos, Sequence: head.Sequence + 1, Previous: head.Tail,
			Late: late, CommitAt: input.Now, Result: *c.Result,
		})
		head.Sequence++
		head.Tail = pos.SegmentID
		if !late {
			head.Watermark = &pos
		}
	}
	return decision
}

func TestConcurrentWorkersDrainOneExactOwnerChain(t *testing.T) {
	t.Parallel()
	s, h := newFixture(t)
	ctx := t.Context()
	owner := batch.Owner{ID: "drain", Epoch: 3}
	admit := queue.AdmittingForTest(t, owner.ID)
	capture := 1_799_000_000.125
	next := math.Nextafter(capture, math.Inf(1))
	seed := rules.Head{Sequence: 7, Tail: "python-tail", ProjectedSequence: 7,
		Watermark: &rules.Position{CaptureAt: capture, SegmentID: "B"}}
	must(t, s.SeedOwner(ctx, admit, owner, seed))
	u, d := staged(owner, "upload", 4,
		unit("z", next, rules.ResultReady), unit("a", capture, rules.ResultReady), unit("A", capture, rules.ResultReady))
	for i := range d.Units {
		d.Units[i].Result = &batch.ResultReceipt{Operation: "op_" + d.Units[i].Unit.Key.SegmentID, Outcome: rules.Silence, Object: batch.ObjectRef{URI: "gs://fixture/result-" + d.Units[i].Unit.Key.SegmentID, Generation: 3}}
	}
	_, err := s.PrepareUpload(ctx, admit, u, d, queue.NewJob{})
	must(t, err)
	jobs := make([]queue.NewJob, 0, len(d.Units))
	for _, item := range d.Units {
		jobs = append(jobs, stageJob(t, h, item, batch.KindCommit))
	}
	must(t, s.Activate(ctx, admit, receipt(u, d), jobs))
	started := make(chan struct{}, len(jobs))
	release := make(chan struct{})
	worker := &commitWorker{s: s, start: started, released: release, failures: make(chan error, len(jobs))}
	h.Start(map[string]queue.Handler{string(batch.KindCommit): worker})
	timeout, cancel := context.WithTimeout(ctx, 4*time.Second)
	defer cancel()
	for range jobs {
		select {
		case <-started:
		case <-timeout.Done():
			close(release)
			t.Fatal("jobs did not concurrently enter guards")
		}
	}
	close(release)
	for _, job := range jobs {
		row := h.Settled(job.Key)
		if row.Outcome == nil || *row.Outcome != queue.TerminalSuccess {
			select {
			case err := <-worker.failures:
				t.Fatal(err)
			default:
				t.Fatalf("commit worker failed: %+v", row)
			}
		}
	}
	if worker.overlap.Load() {
		t.Fatal("workers entered the same owner's drain concurrently")
	}
	must(t, s.SeedOwner(ctx, admit, owner, seed))
	changed := seed
	changed.Tail = "different"
	if err := s.SeedOwner(ctx, admit, owner, changed); !errors.Is(err, ErrConflict) {
		t.Fatalf("changed seed: %v", err)
	}
	for i, want := range []struct {
		id, previous string
		at           float64
		late         bool
	}{
		{"A", "python-tail", capture, true}, {"a", "A", capture, false}, {"z", "a", next, false},
	} {
		var id, previous string
		var at float64
		var late bool
		must(t, s.pool.QueryRow(ctx, `SELECT unit_id,previous_unit,capture_at_s,late_capture FROM batch_units
            WHERE uid=$1 AND engine_epoch=$2 AND log_sequence=$3`, owner.ID, owner.Epoch, seed.Sequence+int64(i)+1).
			Scan(&id, &previous, &at, &late))
		if id != want.id || previous != want.previous || math.Float64bits(at) != math.Float64bits(want.at) || late != want.late {
			t.Errorf("append %d = %q %q %.17g %v, want %+v", i, id, previous, at, late, want)
		}
	}
	must(t, s.SeedOwner(ctx, admit, batch.Owner{ID: owner.ID, Epoch: owner.Epoch + 1}, rules.Head{}))
	if countTenant(t, s, "batch_owners", owner.ID) != 2 {
		t.Fatal("a second epoch replaced the first seed")
	}
}
