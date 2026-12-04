package batch

import (
	"context"
	"encoding/json"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type computeMemory struct {
	queue        *queue.Store
	unit         Unit
	authority    Authority
	grantToken   int64
	expired      *rules.ComputeInput
	charged      int
	transition   rules.ComputeDecision
	settledToken int64
}

func (m *computeMemory) InspectExternal(ctx context.Context, a queue.Admitting, lease ExternalLease) (rules.ComputeInput, error) {
	if err := a.Err(); err != nil {
		return rules.ComputeInput{}, err
	}
	job, err := m.queue.Get(ctx, lease.JobKey)
	if err != nil {
		return rules.ComputeInput{}, err
	}
	in := rules.ComputeInput{Unit: m.unit, AdmissionToken: m.grantToken, Attempt: job.Attempts}
	switch job.State {
	case queue.StateLeased:
		in.CurrentToken = job.Token
		in.Now, in.LeaseUntil = time.Unix(10, 0), time.Unix(20, 0)
	case queue.StateCompleted:
		var result storedReceipt
		if err := json.Unmarshal(job.Checkpoint, &result); err != nil {
			return rules.ComputeInput{}, err
		}
		in.SettledToken, in.SettledResult = job.Token, result.receipt()
	case queue.StateReady, queue.StateWaiting, queue.StateBlocked, queue.StateParked:
	}
	return in, nil
}

func (m *computeMemory) ObserveComputeClaim(_ context.Context, a queue.Admitting, lease ExternalLease, _ bool) (ComputeClaim, error) {
	return ComputeClaim{Attempt: lease.Attempt, Expired: m.expired}, a.Err()
}

func (m *computeMemory) SettleExternal(ctx context.Context, a queue.Admitting, report Settlement, decision rules.ComputeDecision, outcome queue.Outcome) (SettlementReceipt, error) {
	if err := a.Err(); err != nil {
		return SettlementReceipt{}, err
	}
	if report.Action == rules.ComputeRelease && !decision.RefundAttempt {
		m.charged++
	}
	m.transition, m.settledToken = decision, report.Lease.Token
	if err := m.queue.SettleExternal(ctx, report.Lease.JobKey, report.Lease.Token, outcome); err != nil {
		return SettlementReceipt{}, err
	}
	return SettlementReceipt{Disposition: decision.Disposition, Changed: true}, nil
}

func (m *computeMemory) ComputePolicyFacts(_ context.Context, a queue.Admitting, _ ExternalLease) (ComputePolicyRequest, Authority, error) {
	facts := ComputePolicyRequest{ContentID: m.authority.ContentID, Lane: rules.FreshLane, TotalAudioSeconds: 20}
	return facts, m.authority, a.Err()
}

func (*computeMemory) CheckExternal(_ context.Context, a queue.Admitting, _ Authority) error {
	return a.Err()
}

func (*computeMemory) CheckExternalResult(_ context.Context, a queue.Admitting, _ Authority, _ ResultReceipt) error {
	return a.Err()
}

func (m *computeMemory) LeasedUnit(_ context.Context, a queue.Admitting, _ ExternalLease) (Unit, error) {
	return m.unit, a.Err()
}

func (m *computeMemory) Grant(_ context.Context, a queue.Admitting, lease ExternalLease, grant ComputeGrant) error {
	if !grant.Allowed {
		return queue.ErrState
	}
	m.grantToken = lease.Token
	return a.Err()
}

func (*computeMemory) Authorize(_ context.Context, a queue.Admitting, _ ComputePolicyRequest) (ComputeGrant, error) {
	return ComputeGrant{Allowed: true}, a.Err()
}

func (*computeMemory) AuthorizeProvider(_ context.Context, g queue.Guarded, _ PaidRequest) (ComputeGrant, error) {
	return ComputeGrant{}, g.Err()
}

func TestExternalComputeRequiresGrantAndSettlesExactlyOnce(t *testing.T) {
	t.Parallel()
	h := queuetest.Open(t, queuetest.Policy(), Declarations()...)
	upload := batchUpload()
	unit := upload.Units[0]
	unit.RequiresAdmission = true
	memory := &computeMemory{queue: h.Store, unit: unit, authority: uploadAuthority(upload)}
	compute := Compute{Queue: h.Store, Leases: QueueExternal{Queue: h.Store, ExternalSnapshot: memory, CheckpointOnly: true},
		Units: memory, History: memory, Intake: memory, Ledger: memory, Policy: memory}
	delivered := claimGPU(t, compute, unit)
	lease := delivered.Lease

	result := ResultReceipt{Operation: delivered.Operation, Object: ObjectRef{URI: "gs://result/ciphertext", Generation: 3}, Outcome: rules.Success}
	report := Settlement{Lease: lease, Action: rules.ComputeComplete, Result: &result}
	assertSettlement(t, compute, report, rules.ComputeStale, false, queue.ErrLease)

	stale := lease
	stale.Token++
	if _, err := compute.Heartbeat(t.Context(), stale); !errors.Is(err, queue.ErrLease) {
		t.Fatalf("stale heartbeat returned %v", err)
	}
	if _, err := compute.Heartbeat(t.Context(), lease); err != nil {
		t.Fatal(err)
	}
	grant, err := compute.Authorize(t.Context(), lease)
	if err != nil || !grant.Allowed {
		t.Fatalf("grant = %+v, %v", grant, err)
	}
	assertSettlement(t, compute, report, rules.ComputeReady, true, nil)
	assertProviderCommitSuccessor(t, h.Store, unit, result)
	assertSettlement(t, compute, report, rules.ComputeReplay, false, nil)
	changed := result
	changed.Object.Generation++
	report.Result = &changed
	assertSettlement(t, compute, report, rules.ComputeStale, false, queue.ErrLease)
}

func claimGPU(t *testing.T, compute Compute, unit Unit) ComputeLease {
	t.Helper()
	job, err := NewJob(Job{Kind: KindComputeFresh, OwnerID: unit.Key.OwnerID, Epoch: unit.Key.Epoch, SegmentID: unit.Key.SegmentID, UploadID: unit.UploadID})
	if err != nil {
		t.Fatal(err)
	}
	if _, enqueueErr := compute.Queue.Enqueue(t.Context(), job); enqueueErr != nil {
		t.Fatal(enqueueErr)
	}
	if _, claimErr := compute.ClaimGPU(t.Context(), PullRequest{Limit: 1, MaxItemSeconds: 10}); !errors.Is(claimErr, ErrExternalDurationFilter) {
		t.Fatalf("narrow pull returned %v", claimErr)
	}
	claims, err := compute.ClaimGPU(t.Context(), PullRequest{Limit: 1, MaxItemSeconds: 7200})
	if err != nil || len(claims) != 1 {
		t.Fatalf("claims = %d, %v", len(claims), err)
	}
	lease, err := compute.Delivered(t.Context(), claims[0])
	if err != nil {
		t.Fatal(err)
	}
	return lease
}

func assertSettlement(t *testing.T, compute Compute, report Settlement, want rules.ComputeDisposition, changed bool, wantErr error) {
	t.Helper()
	got, err := compute.Settle(t.Context(), report)
	if !errors.Is(err, wantErr) || got.Disposition != want || got.Changed != changed {
		t.Fatalf("settlement = %+v, %v, want %s, changed=%v, err=%v", got, err, want, changed, wantErr)
	}
}

func TestVoluntaryReleaseKeepsBatchAttemptAndUsesRuleDueTime(t *testing.T) {
	t.Parallel()
	policy := queuetest.Policy()
	policy.MaxAttempts = 1
	h := queuetest.Open(t, policy, Declarations()...)
	compute, memory := newComputeTest(h.Store)
	lease := claimGPU(t, compute, memory.unit).Lease
	assertSettlement(t, compute, Settlement{Lease: lease, Action: rules.ComputeRelease}, rules.ComputeRetry, true, nil)
	job, err := h.Store.Get(t.Context(), lease.JobKey)
	if err != nil || job.State != queue.StateWaiting || job.Attempts != 0 || memory.charged != 1 ||
		!memory.transition.DueAt.Equal(time.Unix(15, 0)) {
		t.Fatalf("release job = %+v, batch charges = %d, decision = %+v, err = %v", job, memory.charged, memory.transition, err)
	}
}

func TestReclaimedLeaseAppliesExpiryBeforeDelivery(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name        string
		maxAttempts int
		want        rules.ComputeDisposition
		state       queue.State
	}{
		{"observe expiry cap", 0, rules.ComputeRetry, queue.StateWaiting},
		{"enforce expiry cap", 1, rules.ComputeQuarantine, queue.StateCompleted},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			testReclaimedLease(t, tc.maxAttempts, tc.want, tc.state)
		})
	}
}

func testReclaimedLease(t *testing.T, attemptsCap int, want rules.ComputeDisposition, state queue.State) {
	t.Helper()
	policy := queuetest.Policy()
	policy.Lease = time.Second
	policy.MaxAttempts = 1
	h := queuetest.Open(t, policy, Declarations()...)
	compute, memory := newComputeTest(h.Store)
	before := claimGPU(t, compute, memory.unit)
	memory.expired = &rules.ComputeInput{
		Unit: before.Unit, CurrentToken: before.Lease.Token, Attempt: before.Lease.Attempt,
		Now: time.Unix(11, 0), LeaseUntil: time.Unix(11, 0), ExpiryMaxAttempts: attemptsCap,
	}
	ctx, cancel := context.WithTimeout(t.Context(), 4*time.Second)
	defer cancel()
	claim := awaitReclaim(t, ctx, compute)
	if claim.Token == before.Lease.Token || queue.OperationID(claim.Key, StepCompute) != before.Operation {
		t.Fatal("takeover retained the old token or changed the operation")
	}
	if _, err := compute.Heartbeat(t.Context(), before.Lease); !errors.Is(err, queue.ErrLease) {
		t.Fatalf("heartbeat for expired token: %v", err)
	}
	report := Settlement{Lease: before.Lease, Action: rules.ComputeRelease}
	assertSettlement(t, compute, report, rules.ComputeStale, false, queue.ErrLease)
	if _, err := compute.Delivered(t.Context(), claim); !errors.Is(err, ErrComputeReconciled) {
		t.Fatalf("did not reconcile before handing work to GPU: %v", err)
	}
	job, err := h.Store.Get(t.Context(), claim.Key)
	if err != nil || job.State != state || memory.transition.Disposition != want || memory.settledToken != claim.Token {
		t.Fatalf("reclaim job = %+v, decision = %+v, err = %v", job, memory.transition, err)
	}
}

func newComputeTest(store *queue.Store) (Compute, *computeMemory) {
	upload := batchUpload()
	memory := &computeMemory{queue: store, unit: upload.Units[0], authority: uploadAuthority(upload)}
	bridge := QueueExternal{Queue: store, ExternalSnapshot: memory, Transitions: memory}
	return Compute{Queue: store, Leases: bridge, Units: memory, History: memory, Intake: memory, Ledger: memory, Policy: memory}, memory
}

func awaitReclaim(t *testing.T, ctx context.Context, compute Compute) queue.Leased {
	t.Helper()
	for {
		claims, err := compute.ClaimGPU(ctx, PullRequest{Limit: 1, MaxItemSeconds: 7200})
		if err != nil {
			t.Fatal(err)
		}
		if len(claims) == 1 {
			return claims[0]
		}
		select {
		case <-ctx.Done():
			t.Fatal(ctx.Err())
		case <-time.After(10 * time.Millisecond):
		}
	}
}
