package main

import (
	"context"
	"errors"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/conformance/batchstub"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type scriptedLease struct {
	lease     batch.ComputeLease
	expiresAt time.Duration
	reported  bool
}

func (k *kernel) scriptedLease(ctx context.Context, name string) error {
	lease, err := k.claim(ctx)
	if err != nil {
		return err
	}
	if lease.Lease.Token == 0 {
		return queue.ErrAbsent
	}
	k.scriptLeases[name] = scriptedLease{lease: lease, expiresAt: k.Elapsed() + replayLease}
	return nil
}

func (k *kernel) scriptedHeartbeat(ctx context.Context, name string) error {
	claim, exists := k.scriptLeases[name]
	if !exists || k.Elapsed() >= claim.expiresAt {
		return errUnsupportedVirtualExpiry
	}
	before := claim.lease.Lease
	lease, err := k.compute(kernelQueueFixture{}).Heartbeat(ctx, before)
	if err != nil {
		return err
	}
	claim.lease.Lease, claim.expiresAt = lease, k.Elapsed()+replayLease
	k.scriptLeases[name] = claim
	k.Emit(lease.Key.OwnerID, "unit", lease.Key.SegmentID, "lease", "renewed", nil, map[string]any{"lease": lease.Token})
	k.TagLease(replayLease, lease.LeasedUntil)
	return nil
}

var errUnsupportedVirtualExpiry = errors.New("scripted virtual lease expiry requires a queue clock")

func (k *kernel) scriptedComplete(ctx context.Context, step batchstub.Step) error {
	claim, exists := k.scriptLeases[step.Who]
	if !exists || (!claim.reported && k.Elapsed() >= claim.expiresAt) {
		return errUnsupportedVirtualExpiry
	}
	lease := claim.lease
	if !claim.reported {
		if step.Override != "" {
			return queue.ErrState
		}
		if _, err := k.recognize(ctx, lease); err != nil {
			return err
		}
		claim.reported = true
		k.scriptLeases[step.Who] = claim
		return nil
	}
	recorded, ok := k.results[lease.Unit.Key.SegmentID]
	if !ok {
		return queue.ErrAbsent
	}
	result := recorded.Receipt
	issued := map[string]any{"lease": lease.Lease.Token}
	switch step.Override {
	case "":
	case "uri":
		result.Object.URI += "-mutated"
	case "outcome":
		if result.Outcome == rules.Success {
			result.Outcome = rules.Silence
		} else {
			result.Outcome = rules.Success
		}
	case "token":
		lease.Lease.Token = math.MaxInt64
		issued = nil
	default:
		return queue.ErrState
	}
	receipt, err := k.compute(kernelQueueFixture{}).Settle(ctx, batch.Settlement{
		Lease: lease.Lease, Action: rules.ComputeComplete, Result: &result,
	})
	disposition := "refused_stale"
	switch {
	case err == nil && receipt.Disposition == rules.ComputeReplay:
		disposition = "replay_same"
	case errors.Is(err, queue.ErrLease):
	default:
		return errors.Join(err, queue.ErrState)
	}
	k.Emit(lease.Unit.Key.OwnerID, "unit", lease.Unit.Key.SegmentID, "complete", disposition, nil, issued)
	return nil
}

func (k *kernel) scriptedPoll(ctx context.Context, step batchstub.Step, index int) error {
	upload, ok := k.uploads[step.Upload]
	if !ok {
		return queue.ErrAbsent
	}
	owner := upload.OwnerID
	if step.Owner != "" {
		owner = k.Owners()[step.Owner]
	}
	if owner == "" {
		return queue.ErrState
	}
	status, poll := "not_found", "terminal"
	var issued map[string]any
	if owner == upload.OwnerID && k.erased[owner] {
		status = "erased"
	} else if owner == upload.OwnerID {
		err := k.observeUpload(ctx, upload, func(_ *docstore.Tx, row map[string]any) error {
			view := object(object(row, "batch_go"), "status")
			switch stored := stringField(view, "status"); stored {
			case "completed", "failed":
				status = stored
			case "queued":
				status, poll = "pending", "retry"
			case "processing":
				status, poll = stored, "retry"
			default:
				status, poll = "retry_503", "retry"
			}
			issued = map[string]any{"job": stringField(row, "job_id")}
			return nil
		})
		if err != nil {
			return err
		}
	}
	k.EmitStatus(owner, upload.ContentID, status, poll, index, issued)
	return nil
}
