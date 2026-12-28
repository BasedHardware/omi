package stagedtaskstore

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
)

// Hold the invalidation bracket open until both callers selected the same
// pending work, immediately before their fenced Firestore transactions.
type taskBarrier struct {
	ready   chan struct{}
	release chan struct{}
}

func (b taskBarrier) Begin(ctx context.Context, _ string) func(context.Context, bool) {
	b.ready <- struct{}{}
	select {
	case <-b.release:
	case <-ctx.Done():
	}
	return func(context.Context, bool) {}
}

func (h *resolutionHarness) raceTaskWrites(write func(Promoter) (stagedtasks.Document, error)) []stagedtasks.Document {
	h.t.Helper()
	barrier := taskBarrier{make(chan struct{}, 2), make(chan struct{})}
	var sends reminderCount
	p := Promoter{ResolutionStore: h.store, Items: barrier, Sender: &sends}
	type result struct {
		row stagedtasks.Document
		err error
	}

	done := make(chan result, 2)
	for range 2 {
		go func() {
			row, err := write(p)
			done <- result{row, err}
		}()
	}
	for range 2 {
		select {
		case <-barrier.ready:
		case early := <-done:
			close(barrier.release)
			<-done
			h.t.Fatalf("caller returned before both writes began: %+v", early)
		}
	}
	close(barrier.release)
	a, b := <-done, <-done
	tasks, err := h.bench.Raw.Collection("users/" + h.uid + "/action_items").Documents(h.t.Context()).GetAll()
	if err != nil || len(tasks) != 1 {
		h.t.Fatalf("tasks = %d, read error %v, write errors %v, %v", len(tasks), err, a.err, b.err)
	}
	var rows []stagedtasks.Document
	for _, r := range []result{a, b} {
		if r.err != nil || r.row["task_id"] != tasks[0].Ref.ID {
			h.t.Fatalf("result %v, error %v, stored task %s", r.row, r.err, tasks[0].Ref.ID)
		}
		rows = append(rows, r.row)
	}
	if sends.Load() != 1 {
		h.t.Fatalf("reminders=%d, want one", sends.Load())
	}
	return rows
}

func TestConcurrentAcceptCreatesOneTask(t *testing.T) {
	h := openResolutionHarness(t)
	row := h.seedPending()
	row["expires_at"] = h.now.Add(time.Hour)
	h.seed("candidates/detail", row)
	results := h.raceTaskWrites(func(p Promoter) (stagedtasks.Document, error) {
		return p.AcceptCandidate(t.Context(), h.call, 3, "detail", nil)
	})
	if len(results) != 2 || results[0]["newly_resolved"] == results[1]["newly_resolved"] || results[0]["receipt_id"] != results[1]["receipt_id"] {
		t.Fatalf("expected one new decision and its replay, got %v", results)
	}
}

func TestConcurrentPromoteCreatesOneTask(t *testing.T) {
	h := openResolutionHarness(t)
	h.seed("staged_tasks/a", document{"description": "Fixture"})
	results := h.raceTaskWrites(func(p Promoter) (stagedtasks.Document, error) {
		return p.Promote(t.Context(), h.call)
	})
	if results[0]["candidate_id"] != results[1]["candidate_id"] {
		t.Fatalf("different promoted candidates: %v", results)
	}
}

type reminderCount struct{ atomic.Int32 }

func (c *reminderCount) Reminder(ctx context.Context, _, _, _, _ string) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	if _, ok := ctx.Deadline(); !ok {
		return errors.New("unbounded reminder")
	}
	c.Add(1)
	return nil
}
