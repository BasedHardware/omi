package batch

import (
	"context"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type providerMemory struct {
	mu           sync.Mutex
	unit         Unit
	authority    Authority
	allowed      bool
	reservation  PaidOperation
	vendorResult ResultReceipt
	holdReason   string
	sends        int
	recoveries   int
	recoverable  bool
}

func (m *providerMemory) ProviderUnit(_ context.Context, g queue.Guarded, _ UnitKey) (Unit, Authority, error) {
	return m.unit, m.authority, g.Err()
}

func (m *providerMemory) LookupPaid(_ context.Context, g queue.Guarded, _ PaidRequest) (PaidOperation, bool, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.reservation, m.reservation.State != "", g.Err()
}

func (m *providerMemory) Reserve(_ context.Context, g queue.Guarded, _ PaidRequest) (PaidOperation, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.reservation.State != "" {
		return m.reservation, g.Err()
	}
	m.reservation = PaidOperation{State: PaidReserved}
	return PaidOperation{State: PaidReserved, Created: true}, g.Err()
}

func (m *providerMemory) Settle(_ context.Context, g queue.Guarded, _ PaidRequest, operation PaidOperation) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.reservation = operation
	return g.Err()
}

func (m *providerMemory) HoldProvider(_ context.Context, g queue.Guarded, _ PaidRequest, reason string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.holdReason = reason
	return g.Err()
}

func (*providerMemory) CheckPaid(_ context.Context, g queue.Guarded, _ Authority) error {
	return g.Err()
}

func (*providerMemory) Authorize(_ context.Context, a queue.Admitting, _ ComputePolicyRequest) (ComputeGrant, error) {
	return ComputeGrant{}, a.Err()
}

func (m *providerMemory) AuthorizeProvider(_ context.Context, g queue.Guarded, _ PaidRequest) (ComputeGrant, error) {
	return ComputeGrant{Allowed: m.allowed}, g.Err()
}

func (m *providerMemory) Transcribe(_ context.Context, g queue.Guarded, request PaidRequest) (ResultReceipt, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if g.Err() != nil || m.reservation.State != PaidReserved || request.Service != m.unit.Recognizer {
		return ResultReceipt{}, queue.ErrState
	}
	m.sends++
	m.vendorResult = ResultReceipt{
		Operation: request.Operation, Outcome: rules.Success, Object: ObjectRef{URI: "gs://results/object", Generation: 55},
	}
	return ResultReceipt{}, errTestLostReply
}

func (m *providerMemory) Recover(_ context.Context, g queue.Guarded, request PaidRequest) (ResultReceipt, bool, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.recoveries++
	if request.Operation != m.vendorResult.Operation || request.Service != m.unit.Recognizer ||
		m.holdReason != providerUnresolved {
		return ResultReceipt{}, false, queue.ErrState
	}
	return m.vendorResult, m.recoverable, g.Err()
}

func TestProviderHoldsBeforePayAndRecoversOneCharge(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name                 string
		allowed, recoverable bool
		attempts             int
	}{
		{name: "funding denied"},
		{name: "lost reply recovers only original vendor", allowed: true, recoverable: true},
		{name: "ambiguous operation stays held", allowed: true},
		{name: "exhaustion recovers with successor", allowed: true, recoverable: true, attempts: 1},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			testProvider(t, tc.allowed, tc.recoverable, tc.attempts)
		})
	}
}

func testProvider(t *testing.T, allowed, recoverable bool, attempts int) {
	t.Helper()
	policy := queuetest.Policy()
	if attempts > 0 {
		policy.MaxAttempts = attempts
	}
	h := queuetest.Open(t, policy, Declarations()...)
	upload := batchUpload()
	unit := upload.Units[0]
	unit.Route, unit.Recognizer = rules.Provider, "frozen-speech-service"
	memory := &providerMemory{unit: unit, authority: uploadAuthority(upload), allowed: allowed, recoverable: recoverable}
	worker := ProviderWorker{Queue: h.Store, State: memory, Ledger: memory, Vendor: memory, Policy: memory, Fence: memory}
	h.Start(map[string]queue.Handler{string(KindProvider): worker})
	job, err := NewJob(Job{Kind: KindProvider, OwnerID: unit.Key.OwnerID, Epoch: unit.Key.Epoch, SegmentID: unit.Key.SegmentID, UploadID: unit.UploadID})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := h.Store.Enqueue(t.Context(), job); err != nil {
		t.Fatal(err)
	}
	if recoverable {
		finished := h.Settled(job.Key)
		if *finished.Outcome != queue.TerminalSuccess || len(finished.Checkpoint) == 0 {
			t.Fatal("recovery did not commit the receipt")
		}
		memory.mu.Lock()
		if memory.reservation.Receipt == nil {
			memory.mu.Unlock()
			t.Fatal("reservation did not record a receipt")
		}
		result := *memory.reservation.Receipt
		memory.mu.Unlock()
		assertProviderCommitSuccessor(t, h.Store, unit, result)
	} else {
		h.Until(job.Key, "waits with retained custody", func(j queue.Job) bool {
			memory.mu.Lock()
			defer memory.mu.Unlock()
			return j.State == queue.StateWaiting && (!allowed || memory.recoveries > 0)
		})
	}
	memory.mu.Lock()
	defer memory.mu.Unlock()
	if !allowed && (memory.sends != 0 || memory.reservation.State != "" || memory.holdReason != providerDenied) {
		t.Fatal("denied work reached the paid ledger or vendor")
	}
	if allowed && (memory.sends != 1 || memory.recoveries != 1 || memory.holdReason != providerUnresolved) {
		t.Fatalf("sends=%d recoveries=%d hold=%s", memory.sends, memory.recoveries, memory.holdReason)
	}
}

func assertProviderCommitSuccessor(t *testing.T, store *queue.Store, unit Unit, result ResultReceipt) {
	t.Helper()
	next, err := NewJob(Job{
		Kind: KindCommit, OwnerID: unit.Key.OwnerID, Epoch: unit.Key.Epoch,
		SegmentID: unit.Key.SegmentID, UploadID: unit.UploadID, CommitReceipt: &result,
	})
	if err != nil {
		t.Fatal(err)
	}
	stored, err := store.Get(t.Context(), next.Key)
	if err != nil {
		t.Fatal(err)
	}
	job, err := DecodeJob(stored)
	if err != nil || job.CommitReceipt == nil || job.CommitReceipt.Operation != result.Operation || job.CommitReceipt.Object != result.Object {
		t.Fatalf("successor did not carry the result: %+v, %v", job, err)
	}
}
