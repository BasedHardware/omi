package batch

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type eraseFixture struct {
	trace     []string
	now       time.Time
	fence     EraseFence
	keys      []string
	refuse    bool
	deleteErr error
}

func (f *eraseFixture) CheckErase(_ context.Context, _ queue.Admitting, _ EraseScope) error {
	f.trace = append(f.trace, "authorize")
	if f.refuse {
		return ErrEraseAuthority
	}
	return nil
}

func (f *eraseFixture) RecordErase(_ context.Context, _ queue.Admitting, _ EraseScope) error {
	f.trace = append(f.trace, "journal")
	return nil
}

func (f *eraseFixture) Fence(_ context.Context, _ queue.Admitting, _ EraseScope) (EraseFence, error) {
	f.trace = append(f.trace, "fence")
	return f.fence, nil
}

func (f *eraseFixture) Inventory(_ context.Context, _ queue.Admitting, scope EraseScope, after string, _ int) (ErasePage, error) {
	f.trace = append(f.trace, "inventory")
	if after == "" {
		return ErasePage{Artifacts: []Artifact{{Key: UnitKey{OwnerID: scope.Owner.ID, Epoch: scope.Owner.Epoch}}}, Next: "next"}, nil
	}
	return ErasePage{Prefixes: []string{"prefix"}}, nil
}

func (f *eraseFixture) JobKeys(_ context.Context, _ queue.Admitting, _ EraseScope, _ string, _ int) ([]string, error) {
	f.trace = append(f.trace, "keys")
	return f.keys, nil
}

func (f *eraseFixture) RemoveRows(_ context.Context, _ queue.Admitting, _ EraseScope) error {
	f.trace = append(f.trace, "rows")
	return nil
}

func (f *eraseFixture) DeleteErased(_ context.Context, _ queue.Admitting, _ Artifact) error {
	f.trace = append(f.trace, "delete")
	return f.deleteErr
}

func (f *eraseFixture) DeletePrefix(_ context.Context, _ queue.Admitting, _ EraseScope, _ string) error {
	f.trace = append(f.trace, "prefix")
	return nil
}

func (f *eraseFixture) AdmissionNow(context.Context, queue.Admitting) (time.Time, error) {
	return f.now, nil
}

func (f *eraseFixture) WorkerNow(context.Context, queue.Guarded) (time.Time, error) {
	return f.now, nil
}

func setupErase(t *testing.T) (Eraser, *eraseFixture, EraseScope, queue.NewJob) {
	t.Helper()
	store := queuetest.Open(t, queuetest.Policy(), Declarations()...).Store
	scope := EraseScope{Owner: Owner{ID: "fixture", Epoch: 1}, Kind: EraseConversation, ConversationID: "conversation"}
	n, err := NewJob(Job{Kind: KindComputeFresh, OwnerID: scope.Owner.ID, Epoch: 1, SegmentID: "target", FundingExempt: true})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := store.Enqueue(t.Context(), n); err != nil {
		t.Fatal(err)
	}
	f := &eraseFixture{keys: []string{n.Key}}
	return Eraser{Queue: store, Backend: f, Objects: f, Clock: f}, f, scope, n
}

func TestUnverifiedEraseNeverJournalsFencesOrDeletes(t *testing.T) {
	t.Parallel()
	e, f, scope, n := setupErase(t)
	f.refuse = true
	if err := e.Erase(t.Context(), scope, f, f); !errors.Is(err, ErrEraseAuthority) {
		t.Fatalf("expected authority refusal, got %v", err)
	}
	if got := strings.Join(f.trace, " "); got != "authorize" {
		t.Fatalf("refused erase called more than authority: %s", got)
	}
	if _, err := e.Queue.Get(t.Context(), n.Key); err != nil {
		t.Fatal("refused erase changed the job")
	}
}

func TestEraseDeletesEveryObjectPageBeforeAnyRow(t *testing.T) {
	t.Parallel()
	e, f, scope, n := setupErase(t)
	f.deleteErr = errors.New("fixture storage unavailable")
	if err := e.Erase(t.Context(), scope, f, f); !errors.Is(err, f.deleteErr) {
		t.Fatalf("erase did not return the storage failure: %v", err)
	}
	if got := strings.Join(f.trace, " "); got != "authorize journal fence inventory delete" {
		t.Fatalf("erase continued to rows on storage failure: %s", got)
	}
	if _, err := e.Queue.Get(t.Context(), n.Key); err != nil {
		t.Fatal("failed cleanup discarded the queue reference")
	}
	f.deleteErr, f.trace = nil, nil
	if err := e.Erase(t.Context(), scope, f, f); err != nil {
		t.Fatal(err)
	}
	if got := strings.Join(f.trace, " "); got != "authorize journal fence inventory delete inventory prefix keys rows" {
		t.Fatalf("erase ran in the wrong order: %s", got)
	}
	if _, err := e.Queue.Enqueue(t.Context(), n); !errors.Is(err, queue.ErrErased) {
		t.Fatalf("erased key was admitted: %v", err)
	}
}

func TestEraseWaitsForDurableGPUDeadlineThenRejectsLateSettle(t *testing.T) {
	t.Parallel()
	e, f, scope, n := setupErase(t)
	ctx := t.Context()
	leases, err := e.Queue.LeaseExternal(ctx, []string{n.Kind}, 1)
	if err != nil || len(leases) != 1 {
		t.Fatalf("lease fixture: count=%d err=%v", len(leases), err)
	}
	f.now = time.Date(2026, 12, 3, 0, 0, 0, 0, time.UTC)
	maxLease := 2 * time.Minute
	f.fence = EraseFence{DrainFrom: f.now, MaxGPULease: maxLease}
	got, ok := errors.AsType[*ErasePendingError](e.Erase(ctx, scope, f, f))
	if !ok || got.RetryAfter != maxLease+10*time.Minute {
		t.Fatalf("expected the full durable wait: %v", got)
	}
	if got := strings.Join(f.trace, " "); got != "authorize journal fence" {
		t.Fatalf("cleanup overlapped the wait: %s", got)
	}
	f.now = f.now.Add(maxLease + GPUUploadGrace)
	if err := e.Erase(ctx, scope, f, f); err != nil {
		t.Fatal(err)
	}
	if err := e.Queue.SettleExternal(ctx, n.Key, leases[0].Token, queue.Done()); !errors.Is(err, queue.ErrLease) {
		t.Fatalf("late settlement survived erasure: %v", err)
	}
}
