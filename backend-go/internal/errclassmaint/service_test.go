package errclassmaint

import (
	"context"
	"encoding/json"
	"errors"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/errclassmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type logStub func(context.Context, queue.Guarded, Query) LogRead

func (f logStub) Read(ctx context.Context, g queue.Guarded, q Query) (LogRead, error) {
	return f(ctx, g, q), nil
}

type baselineStub struct {
	loads atomic.Int32
	saves atomic.Int32
	err   error
}

func (s *baselineStub) Load(_ context.Context, _ queue.Guarded, _ []string) (Snapshot, int, error) {
	s.loads.Add(1)
	return Snapshot{}, 1, s.err
}

func (s *baselineStub) Commit(_ context.Context, _ queue.Guarded, _ Snapshot, _ rules.Result, _ int64) (int, error) {
	s.saves.Add(1)
	return 1, nil
}

func newService(t *testing.T, logs LogReader, store BaselineStore, now time.Time, cfg Config) (*Service, *queuetest.Harness) {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy(), Declaration())
	svc, err := New(h.Store, logs, store, clock.Fixed{T: now}, cfg)
	if err != nil {
		t.Fatal(err)
	}
	return svc, h
}

func checkOracleTick(t *testing.T, tick oracleTick, now time.Time) {
	t.Helper()
	var next atomic.Int32
	reader, err := NewLoggingReader("based-hardware", func(_ context.Context, _ queue.Guarded, body []byte) (int, []byte, error) {
		index := int(next.Add(1)) - 1
		if index >= len(tick.Passes) {
			return 0, nil, errors.New("unexpected page")
		}
		var got logRequest
		if err := json.Unmarshal(body, &got); err != nil {
			return 0, nil, err
		}
		if asJSON(t, got) != asJSON(t, tick.Requests[index]) {
			t.Errorf("request %d = %s, want %s", index, asJSON(t, got), asJSON(t, tick.Requests[index]))
		}
		response := tick.Passes[index]
		var status int
		if err := json.Unmarshal(response[0], &status); err != nil {
			return 0, nil, err
		}
		raw, err := json.Marshal(struct {
			Entries json.RawMessage `json:"entries"`
		}{response[1]})
		return status, raw, err
	})
	if err != nil {
		t.Fatal(err)
	}
	store := &baselineStub{}
	svc, h := newService(t, reader, store, now, DefaultConfig())
	h.Start(map[string]queue.Handler{Kind: svc})
	job, err := svc.Admit(t.Context(), now.Truncate(Period))
	if err != nil {
		t.Fatal(err)
	}
	got := getReceipt(t, h.Settled(job.Key))
	if got.Outcome != tick.Summary.Outcome || got.LogEntries != tick.Summary.Entries || got.Classes != tick.Summary.Classes ||
		len(got.Fired) != tick.Summary.Fired || got.FirestoreReads != 0 || next.Load() != 2 {
		t.Fatalf("Go receipt = %s; Python summary = %s, requests=%d", asJSON(t, got), asJSON(t, tick.Summary), next.Load())
	}
	if got.Outcome != SweepOK && (store.loads.Load() != 0 || store.saves.Load() != 0 || got.RedisOps != 0) {
		t.Fatalf("fail-closed read touched Redis: %s", asJSON(t, got))
	}
	previous := Receipt{Fired: []rules.Alert{{Fingerprint: "old", Service: "backend"}}}
	equalJSON(t, Metrics(previous, got), tick.Metrics)
	if reports := h.Reports(); len(reports) != 0 {
		t.Fatalf("worker reported %v", reports)
	}
}

func getReceipt(t *testing.T, job queue.Job) Receipt {
	t.Helper()
	receipt, ok := Stored(job.Checkpoint)
	if !ok {
		t.Fatalf("missing receipt: %+v", job)
	}
	return receipt
}

func TestTwoRunnersOneTickSweepOnce(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 10, 21, 30, 0, 0, time.UTC)
	var logCalls atomic.Int32
	inRead, release := make(chan struct{}), make(chan struct{})
	var unblock sync.Once
	defer unblock.Do(func() { close(release) })
	logs := logStub(func(ctx context.Context, _ queue.Guarded, _ Query) LogRead {
		if logCalls.Add(1) == 1 {
			close(inRead)
			select {
			case <-release:
			case <-ctx.Done():
				return LogRead{Stop: StopDeadline}
			}
		}
		return LogRead{}
	})
	store := &baselineStub{}
	svc, h := newService(t, logs, store, now, DefaultConfig())
	h.Start(map[string]queue.Handler{Kind: svc})
	h.Start(map[string]queue.Handler{Kind: svc})
	var admissions sync.WaitGroup
	keys := make([]string, 2)
	for i := range keys {
		admissions.Go(func() {
			job, err := svc.Admit(t.Context(), now)
			if err != nil {
				t.Error(err)
			}
			keys[i] = job.Key
		})
	}
	admissions.Wait()
	wantKey := "error_class_sweep:2026-12-10T21:30:00Z"
	if keys[0] != wantKey || keys[1] != wantKey {
		t.Fatalf("admitted keys %v, want repeated %s", keys, wantKey)
	}
	select {
	case <-inRead:
	case <-time.After(10 * time.Second):
		t.Fatal("first tick did not enter read")
	}
	later, err := svc.Admit(t.Context(), now.Add(Period))
	if err != nil {
		t.Fatal(err)
	}
	if got := h.Until(later.Key, "admitted", func(queue.Job) bool { return true }); got.Attempts != 0 {
		t.Fatalf("later tick overlapped: %+v", got)
	}
	unblock.Do(func() { close(release) })
	first, second := h.Settled(wantKey), h.Settled(later.Key)
	for _, job := range []queue.Job{first, second} {
		r := getReceipt(t, job)
		if job.Attempts != 1 || r.Outcome != SweepOK {
			t.Fatalf("tick %s attempts=%d receipt=%s", job.Key, job.Attempts, asJSON(t, r))
		}
	}
	if logCalls.Load() != 4 || store.saves.Load() != 2 {
		t.Fatalf("reads=%d commits=%d across two distinct ticks", logCalls.Load(), store.saves.Load())
	}
}

func TestStoreFailuresMapToDeclaredCauses(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 10, 21, 30, 0, 0, time.UTC)
	store := &baselineStub{err: errors.New("unavailable")}
	svc, h := newService(t, logStub(func(context.Context, queue.Guarded, Query) LogRead { return LogRead{} }),
		store, now, DefaultConfig())
	h.Start(map[string]queue.Handler{Kind: svc})
	job, err := svc.Admit(t.Context(), now)
	if err != nil {
		t.Fatal(err)
	}
	settled := h.Settled(job.Key)
	receipt := getReceipt(t, settled)
	if settled.Reason == nil || *settled.Reason != CauseBaselineUnavailable || store.saves.Load() != 0 || receipt.RedisOps != 1 ||
		receipt.Outcome != SweepError || len(receipt.Fired) != 0 {
		t.Fatalf("job outcome=%+v receipt=%+v writes=%d", settled.Outcome, receipt, store.saves.Load())
	}
}
