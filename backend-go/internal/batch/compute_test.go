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
	queue      *queue.Store
	unit       Unit
	authority  Authority
	grantToken int64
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
		Units: memory, Intake: memory, Ledger: memory, Policy: memory}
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
	assertCommitSuccessor(t, h.Store, unit, result)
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
	if _, err := compute.Queue.Enqueue(t.Context(), job); err != nil {
		t.Fatal(err)
	}
	if _, err := compute.ClaimGPU(t.Context(), PullRequest{Limit: 1, MaxItemSeconds: 10}); !errors.Is(err, ErrExternalDurationFilter) {
		t.Fatalf("narrow pull returned %v", err)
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
