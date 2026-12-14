package errclassmaint

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/errclassmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestInvalidInputs(t *testing.T) {
	t.Parallel()
	_, job := NewJob(time.Time{})
	_, offTick := NewJob(time.Unix(1, 0))
	_, logs := NewLoggingReader("", nil)
	_, redis := NewRedisBaseline(nil)
	_, service := New(nil, nil, nil, nil, DefaultConfig())
	for _, err := range []error{job, offTick, logs, redis, service} {
		if !errors.Is(err, ErrInvalid) {
			t.Errorf("want ErrInvalid, got %v", err)
		}
	}
}

func TestLoggingFailure(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name      string
		status    int
		body      string
		cause     error
		stop      Stop
		interrupt error
	}{
		{"denied", 403, "", errors.New("credential setup"), StopPermission, nil},
		{"deadline", 0, "", fmt.Errorf("post: %w", context.DeadlineExceeded), StopDeadline, nil},
		{"ordinary", 0, "", errors.New("context deadline exceeded"), StopRead, nil},
		{"null", 200, "null", nil, StopRead, nil},
		{"malformed", 200, "{", nil, StopRead, nil},
		{"canceled", 0, "", fmt.Errorf("post: %w", context.Canceled), "", context.Canceled},
		{"lease", 403, "", fmt.Errorf("post: %w", queue.ErrLease), "", queue.ErrLease},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			calls := 0
			reader, err := NewLoggingReader("test", func(context.Context, queue.Guarded, []byte) (int, []byte, error) {
				calls++
				if calls == 1 {
					return 200, []byte(`{"entries":[{}],"nextPageToken":"next"}`), nil
				}
				return tc.status, []byte(tc.body), tc.cause
			})
			if err != nil {
				t.Fatal(err)
			}
			got, err := reader.Read(t.Context(), queuetest.Guarded(t, Tenant, Kind), Query{Pass: MainPass, Pages: 2, Examine: 2, Limit: 1})
			if !errors.Is(err, tc.interrupt) || got.Stop != tc.stop || len(got.Entries) != 1 || calls != 2 {
				t.Fatalf("read=%+v err=%v calls=%d", got, err, calls)
			}
		})
	}
}

func TestRedisCommandIdentity(t *testing.T) {
	t.Parallel()
	origin := queue.Classify(context.DeadlineExceeded, queue.Fail(CauseRejected))
	store, err := NewRedisBaseline(func(context.Context, queue.Guarded, ...string) ([]string, error) {
		return nil, fmt.Errorf("remote text: %w", origin)
	})
	if err != nil {
		t.Fatal(err)
	}
	g := queuetest.Guarded(t, Tenant, Kind)
	fields := []string{"fp"}
	_, loads, loadErr := store.Load(t.Context(), g, fields)
	saves, saveErr := store.Commit(t.Context(), g, Snapshot{fields: fields, version: []string{"", "0"}}, rules.Result{}, 0)
	if loads != 1 || saves != 1 {
		t.Fatalf("load=%d commit=%d", loads, saves)
	}
	for _, failure := range []error{loadErr, saveErr} {
		if !errors.Is(failure, errBaseline) || !errors.Is(failure, context.DeadlineExceeded) || failure.Error() != errBaseline.Error() {
			t.Fatalf("lost cause or exposed remote text: %v", failure)
		}
		if got := queue.FromError(failure, CauseStepFailed); got != queue.Fail(CauseRejected) {
			t.Fatalf("lost classification: %v", got)
		}
	}
}

func TestRedisInvalidReply(t *testing.T) {
	t.Parallel()
	for _, reply := range [][]string{nil, {"null", "0"}, {"{", "0"}, {"", "2"}} {
		store, err := NewRedisBaseline(func(context.Context, queue.Guarded, ...string) ([]string, error) { return reply, nil })
		if err != nil {
			t.Fatal(err)
		}
		_, _, err = store.Load(t.Context(), queuetest.Guarded(t, Tenant, Kind), []string{"fp"})
		if !errors.Is(err, errBaseline) {
			t.Errorf("reply=%v err=%v", reply, err)
		}
	}
}

// Observe the handler's decision before the worker applies it to the live job.
type observedService struct {
	*Service
	result chan queue.Outcome
}

func (s observedService) Work(ctx context.Context, r *queue.Run) queue.Outcome {
	outcome := s.Service.Work(ctx, r)
	select {
	case s.result <- outcome:
	default:
	}
	return outcome
}

func TestQueueInterruptions(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name    string
		logging bool
		cause   error
		want    queue.Outcome
	}{
		{"logging-cancel", true, context.Canceled, queue.Abort()},
		{"redis-lease", false, queue.ErrLease, queue.Abort()},
		{"redis-cancel", false, context.Canceled, queue.Abort()},
		{"redis-classified", false, queue.Classify(errors.New("terminal"), queue.Fail(CauseRejected)), queue.Fail(CauseRejected)},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			now := time.Unix(1800, 0).UTC()
			cause := fmt.Errorf("adapter: %w", tc.cause)
			logs, err := NewLoggingReader("test", func(context.Context, queue.Guarded, []byte) (int, []byte, error) {
				if tc.logging {
					return 0, nil, cause
				}
				return 200, []byte(`{"entries":[{}]}`), nil
			})
			if err != nil {
				t.Fatal(err)
			}
			store, err := NewRedisBaseline(func(context.Context, queue.Guarded, ...string) ([]string, error) { return nil, cause })
			if err != nil {
				t.Fatal(err)
			}
			svc, h := newService(t, logs, store, now, DefaultConfig())
			handler := observedService{svc, make(chan queue.Outcome, 1)}
			h.Start(map[string]queue.Handler{Kind: handler})
			job, err := svc.Admit(t.Context(), now)
			if err != nil {
				t.Fatal(err)
			}
			select {
			case got := <-handler.result:
				if got != tc.want {
					t.Fatalf("got %v want %v", got, tc.want)
				}
			case <-time.After(10 * time.Second):
				t.Fatal("no worker outcome")
			}
			got := h.Until(job.Key, "claimed", func(j queue.Job) bool { return j.Attempts > 0 })
			if _, ok := Stored(got.Checkpoint); ok {
				t.Fatal("interrupted job wrote receipt")
			}
		})
	}
}

func TestStoredRejectsInvalidClasses(t *testing.T) {
	t.Parallel()
	now := time.Unix(1800, 0).UTC()
	for _, tc := range []struct {
		stop    Stop
		outcome SweepOutcome
	}{
		{"", "foreign"}, {"foreign", SweepError}, {StopPermission, SweepOK}, {StopDeadline, SweepTruncated},
	} {
		data, err := json.Marshal(Receipt{Tick: now, Now: now, Outcome: tc.outcome, Passes: map[Pass]PassReceipt{
			MainPass: {Stop: tc.stop, Exhausted: tc.stop == ""}, WarningPass: {Exhausted: true},
		}})
		if err != nil {
			t.Fatal(err)
		}
		if _, ok := Stored(data); ok {
			t.Errorf("accepted %s", data)
		}
	}
}

func TestInvalidStopFailsClosed(t *testing.T) {
	t.Parallel()
	now := time.Unix(1800, 0).UTC()
	store := &baselineStub{}
	logs := logStub(func(context.Context, queue.Guarded, Query) LogRead { return LogRead{Stop: "remote text"} })
	svc, h := newService(t, logs, store, now, DefaultConfig())
	h.Start(map[string]queue.Handler{Kind: svc})
	job, err := svc.Admit(t.Context(), now)
	if err != nil {
		t.Fatal(err)
	}
	got := getReceipt(t, h.Settled(job.Key))
	if got.Outcome != SweepError || got.Passes[MainPass].Stop != StopRead || store.loads.Load() != 0 {
		t.Fatalf("unexpected receipt: %+v", got)
	}
}

func TestCommitDeadlineRetriesWithoutFirings(t *testing.T) {
	t.Parallel()
	now := time.Unix(1800, 0).UTC()
	store, err := NewRedisBaseline(func(_ context.Context, _ queue.Guarded, args ...string) ([]string, error) {
		if args[1] == loadScript {
			return []string{"", "0"}, nil
		}
		return nil, fmt.Errorf("commit: %w", context.DeadlineExceeded)
	})
	if err != nil {
		t.Fatal(err)
	}
	logs := logStub(func(context.Context, queue.Guarded, Query) LogRead { return LogRead{Entries: make([]Entry, 20)} })
	svc, h := newService(t, logs, store, now, DefaultConfig())
	h.Start(map[string]queue.Handler{Kind: svc})
	job, err := svc.Admit(t.Context(), now)
	if err != nil {
		t.Fatal(err)
	}
	settled := h.Settled(job.Key)
	got := getReceipt(t, settled)
	if settled.Reason == nil || *settled.Reason != CauseBaselineUnavailable || got.RedisOps != 2 || got.Outcome != SweepError || len(got.Fired) != 0 {
		t.Fatalf("commit deadline: job=%+v receipt=%+v", settled, got)
	}
}

func TestAdmissionErrors(t *testing.T) {
	t.Parallel()
	now := time.Unix(1800, 0).UTC()
	logs := logStub(func(context.Context, queue.Guarded, Query) LogRead { return LogRead{} })
	store := &baselineStub{}
	svc, h := newService(t, logs, store, now, DefaultConfig())
	cfg := DefaultConfig()
	cfg.Deadline = 0
	if _, err := New(h.Store, logs, store, clock.Fixed{T: now}, cfg); !errors.Is(err, ErrInvalid) {
		t.Fatalf("invalid deadline: %v", err)
	}

	if _, err := svc.Admit(t.Context(), now.Add(time.Second)); !errors.Is(err, ErrInvalid) {
		t.Fatalf("tick: %v", err)
	}
	if err := h.Store.Erase(t.Context(), Tenant, func() error { return nil }); err != nil {
		t.Fatal(err)
	}
	if _, err := svc.Admit(t.Context(), now); !errors.Is(err, queue.ErrErased) {
		t.Fatalf("erased tenant: %v", err)
	}
}

func TestAdaptersCheckGuardBeforeIO(t *testing.T) {
	t.Parallel()
	logs, err := NewLoggingReader("test", func(context.Context, queue.Guarded, []byte) (int, []byte, error) {
		t.Fatal("unexpected logging call")
		return 0, nil, queue.ErrLease
	})
	if err != nil {
		t.Fatal(err)
	}
	store, err := NewRedisBaseline(func(context.Context, queue.Guarded, ...string) ([]string, error) {
		t.Fatal("unexpected Redis call")
		return nil, queue.ErrLease
	})
	if err != nil {
		t.Fatal(err)
	}
	q := Query{Limit: 1, Examine: 1, Pages: 1, Pass: MainPass}
	var g queue.Guarded
	if _, readErr := logs.Read(t.Context(), g, q); !errors.Is(readErr, queue.ErrLease) {
		t.Fatalf("read: %v", readErr)
	}
	if _, ops, loadErr := store.Load(t.Context(), g, []string{"fp"}); ops != 0 || !errors.Is(loadErr, queue.ErrLease) {
		t.Fatalf("load: %v ops=%d", loadErr, ops)
	}
	q.Pass = "unknown"
	if read, readErr := logs.Read(t.Context(), queuetest.Guarded(t, Tenant, Kind), q); readErr != nil || read.Stop != StopRead {
		t.Fatalf("unknown pass: %+v err=%v", read, readErr)
	}
}
