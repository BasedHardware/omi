package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"maps"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchledger"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
	"github.com/BasedHardware/omi/backend-go/internal/conformance/batchstub"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func (k *kernel) admit(ctx context.Context, ref string) error {
	u, err := k.Upload(ref, k.replayNow().Add(rules.ComputeInputWindow))
	if err != nil {
		return err
	}
	if old, found := k.uploads[ref]; found {
		u = old
	}
	if k.erased[u.OwnerID] {
		k.Emit(u.OwnerID, "owner", u.OwnerID, "privacy_refusal", "refused",
			map[string]any{"generation": u.PrivacyGeneration, "scope": "owner"}, nil)
		return nil
	}
	if !k.seeded[u.OwnerID] {
		if seedErr := k.seed(ctx, u); seedErr != nil {
			return seedErr
		}
		k.seeded[u.OwnerID] = true
	}
	out, err := k.admission.Admit(ctx, u)
	if errors.Is(err, batchledger.ErrPrivacy) {
		k.Emit(u.OwnerID, "owner", u.OwnerID, "privacy_refusal", "refused",
			map[string]any{"generation": u.PrivacyGeneration, "scope": "owner"}, nil)
		return nil
	}
	if err != nil {
		return err
	}
	k.emitAdmission(ref, u, out)
	return nil
}

func (k *kernel) emitAdmission(ref string, u batch.Upload, out rules.AdmissionDecision) {
	var shared, issued map[string]any
	if out.Disposition == rules.Accepted || out.Disposition == rules.CacheHit {
		k.uploads[ref] = u
		issued = map[string]any{"job": out.UploadID}
		shared = map[string]any{"sibling_count": len(out.Units), "ledger_outcome": "created"}
		if out.Disposition == rules.CacheHit {
			shared["ledger_outcome"] = "reused"
		}
	}
	k.Emit(u.OwnerID, "upload", u.ContentID, "intake", string(out.Disposition), shared, issued)
	if out.Disposition == rules.Accepted {
		for _, item := range out.Units {
			disposition := "enqueued"
			if item.State == rules.Held {
				disposition = "held_unfunded"
			}
			_, seconds := k.Interval(item.Unit.Key.SegmentID)
			k.Emit(u.OwnerID, "unit", item.Unit.Key.SegmentID, "admission", disposition,
				map[string]any{"kind": "sync_v2", "order_key": fmt.Sprintf("%04d", item.Unit.Ordinal), "priority": "fresh", "duration": seconds,
					"route": string(item.Unit.Route), "own_key": false, "privacy_generation": u.PrivacyGeneration}, nil)
			k.TagCapture(item.Unit.Position.CaptureAt)
			if item.Reason == rules.AllowanceHold {
				k.Emit(u.OwnerID, "unit", item.Unit.Key.SegmentID, "allowance_hold", "held_unfunded", nil, nil)
			}
		}
	}
}

func (k *kernel) seed(ctx context.Context, u batch.Upload) error {
	owner := batch.Owner{ID: u.OwnerID, Epoch: u.Epoch}
	h := sha256.Sum256([]byte(u.OwnerID))
	id := hex.EncodeToString(h[:])
	return k.queue.Tenant(ctx, u.OwnerID, func(scope *queue.Scope) error {
		err := k.observer.Fenced(ctx, scope.Admitting(), u.OwnerID, func(tx *docstore.Tx) error {
			for _, row := range []struct {
				collection, id string
				fields         map[string]any
			}{
				{"users", u.OwnerID, map[string]any{"data_protection_level": "standard"}},
				{replayOwners, id, map[string]any{"batch_engine": "go", "batch_engine_epoch": u.Epoch}},
				{"batch_pipeline_privacy", id, map[string]any{"generation": u.PrivacyGeneration, "blocked": false, "purging": false, "memo_schema": 1, "memo_token": "11111111111111111111111111111111"}},
				{"batch_pipeline_privacy_global", "epoch", map[string]any{"value": "recorded-global-epoch", "seq": 1, "frozen": false}},
			} {
				ref, err := docstore.Doc(row.collection, row.id)
				if err != nil {
					return err
				}
				if err := tx.Set(ref, row.fields); err != nil {
					return err
				}
			}
			return nil
		})
		if err != nil {
			return err
		}
		return k.store.SeedOwner(ctx, scope.Admitting(), owner, rules.Head{})
	})
}

func (k *kernel) purge(ctx context.Context, ownerRef string) error {
	uid := k.Owners()[ownerRef]
	if uid == "" {
		return queue.ErrState
	}
	if err := k.queue.EraseQueue(ctx, uid); err != nil {
		return err
	}
	k.erased[uid] = true
	k.Emit(uid, "owner", uid, "purge", "purged", map[string]any{"scope": "owner"}, nil)
	k.unsupported = append(k.unsupported, "firestore_purge")
	return nil
}

func (k *kernel) compute(fixture kernelQueueFixture) batch.Compute {
	external := batchstore.External{Store: k.store, Settler: fixture, MaxAttempts: 3}
	return batch.Compute{Queue: k.queue,
		Leases: batch.QueueExternal{Queue: k.queue, ExternalSnapshot: external, Transitions: external},
		Units:  k.store, History: external, Intake: external, Policy: k, Ledger: k}
}

func (k *kernel) CheckExternal(ctx context.Context, a queue.Admitting, auth batch.Authority) error {
	return k.ledger.CheckExternal(ctx, a, auth)
}

func (k *kernel) CheckExternalResult(ctx context.Context, a queue.Admitting, auth batch.Authority, result batch.ResultReceipt) error {
	for _, recorded := range k.results {
		if recorded.Receipt.Object == result.Object && a.Tenant() == auth.Owner.ID {
			return k.ledger.CheckExternal(ctx, a, auth)
		}
	}
	return queue.ErrAbsent
}

func (k *kernel) claim(ctx context.Context) (batch.ComputeLease, error) {
	compute := k.compute(kernelQueueFixture{retry: true})
	for range 1024 {
		claims, err := compute.ClaimGPU(ctx, batch.PullRequest{Limit: 1, MaxItemSeconds: 7200})
		if err != nil || len(claims) == 0 {
			return batch.ComputeLease{}, err
		}
		lease, err := compute.Delivered(ctx, claims[0])
		if errors.Is(err, batch.ErrComputeReconciled) {
			prior, ok := k.lost[claims[0].Subject]
			if !ok {
				return batch.ComputeLease{}, err
			}
			k.emitRetry(prior.lease, "lease_expired")
			continue
		}
		if err != nil {
			return batch.ComputeLease{}, err
		}
		k.Emit(lease.Unit.Key.OwnerID, "unit", lease.Unit.Key.SegmentID, "lease", "leased",
			map[string]any{"attempt": lease.Lease.Attempt}, map[string]any{"lease": lease.Lease.Token})
		k.TagLease(replayLease, lease.Lease.LeasedUntil)
		return lease, nil
	}
	return batch.ComputeLease{}, queue.ErrState
}

func (k *kernel) pauseClaim(ctx context.Context, worker string) error {
	claim, err := k.claim(ctx)
	if err == nil && claim.Lease.Token != 0 {
		k.claims[worker] = claim
	}
	return err
}

func (k *kernel) recognize(ctx context.Context, lease batch.ComputeLease) error {
	unit := lease.Unit
	sid := unit.Key.SegmentID
	result, recovered := k.results[sid]
	if recovered && (result.Fault == "delay_once" || result.Fault == "lose_response_once") {
		delete(k.lost, sid)
		result.Fault = ""
	} else {
		var err error
		result, err = k.Recognize(lease)
		if err != nil {
			return err
		}
		recovered = false
	}
	compute := k.compute(kernelQueueFixture{})
	grant, err := compute.Authorize(ctx, lease.Lease)
	if err != nil || !grant.Allowed {
		return errors.Join(err, queue.ErrState)
	}
	if !recovered && result.Receipt.VAD.SpeechSamples > 0 {
		interval, seconds := k.Interval(sid)
		k.Emit(unit.Key.OwnerID, "unit", sid, "recovery", "prepared",
			map[string]any{"service": "parakeet", "intent_state": "prepared"}, map[string]any{"intent": lease.Operation})
		k.TagOperation(batchcompare.External{Op: "gpu_admit", Service: "parakeet", Identity: lease.Operation,
			AudioS: seconds, Interval: interval, Target: sid})
	}
	k.results[sid] = result
	switch result.Fault {
	case "delay_once":
		k.delayed = &lease
		return nil
	case "lose_response_once":
		k.lost[sid] = lostCompute{lease: lease, expiresAt: k.Elapsed() + replayLease}
		return nil
	}
	return k.settleCompute(ctx, lease, result)
}

func (k *kernel) settleCompute(ctx context.Context, lease batch.ComputeLease, result batchstub.RecordedResult) error {
	unit := lease.Unit
	report := batch.Settlement{Lease: lease.Lease, Action: rules.ComputeComplete, Result: &result.Receipt}
	f := kernelQueueFixture{queue: k.queue}
	emptySpeech := result.Receipt.Outcome == rules.NoRecoverableSpeech
	if result.Fault == "fail_retryable_once" || emptySpeech {
		report.Action, report.Result = rules.ComputeFail, nil
		report.Evidence.Quarantine = emptySpeech
		report.Evidence.SpeechSeconds, report.Evidence.VAD = result.Receipt.SpeechSeconds, result.Receipt.VAD
		f.terminal = emptySpeech || lease.Lease.Attempt >= 3
		f.retry, f.waitScript = !f.terminal, !f.terminal
	} else {
		var err error
		f.commit, err = batch.NewJob(batch.Job{Kind: batch.KindCommit, OwnerID: unit.Key.OwnerID, Epoch: unit.Key.Epoch,
			SegmentID: unit.Key.SegmentID, UploadID: unit.UploadID, CommitReceipt: &result.Receipt})
		if err != nil {
			return err
		}
	}
	receipt, err := k.compute(f).Settle(ctx, report)
	if err != nil {
		return err
	}
	issued := map[string]any{"lease": lease.Lease.Token}
	switch receipt.Disposition {
	case rules.ComputeReady:
		issued["result"] = result.Receipt.Object.URI
		k.Emit(unit.Key.OwnerID, "unit", unit.Key.SegmentID, "complete", "result_ready",
			map[string]any{"outcome": string(result.Receipt.Outcome), "language_receipt_present": false}, issued)
	case rules.ComputeRetry:
		k.retryDue[lease.Lease.JobKey] = k.Elapsed() + rules.ComputeRetryDelay(lease.Lease.Attempt)
		k.emitRetry(lease, "worker_failed")
	case rules.ComputeQuarantine:
		k.Emit(unit.Key.OwnerID, "unit", unit.Key.SegmentID, "quarantine", "held",
			map[string]any{"cause": "worker_failed", "attempt": lease.Lease.Attempt, "held": true}, issued)
	case rules.ComputeReplay, rules.ComputeStale, rules.ComputeDeadLetter, rules.ComputeWait:
		return fmt.Errorf("unexpected compute disposition %s", receipt.Disposition)
	}
	return nil
}

func (k *kernel) drain(ctx context.Context) error {
	for _, uid := range slices.Sorted(maps.Values(k.Owners())) {
		if k.seeded[uid] && !k.erased[uid] {
			if err := k.settleAllowance(ctx, uid, nil); err != nil {
				return err
			}
		}
	}
	for range 1024 {
		lease, err := k.claim(ctx)
		if err != nil {
			return fmt.Errorf("claim: %w", err)
		}
		if lease.Lease.Token == 0 {
			break
		}
		if err := k.recognize(ctx, lease); err != nil {
			return fmt.Errorf("recorded compute: %w", err)
		}
	}
	if k.delayed != nil {
		lease := *k.delayed
		k.delayed = nil
		if err := k.recognize(ctx, lease); err != nil {
			return fmt.Errorf("settle delayed compute: %w", err)
		}
	}
	workers, err := k.workers(ctx)
	if err != nil {
		return err
	}
	err = k.awaitWorkers(ctx)
	workers.Stop()
	if err != nil {
		return errors.Join(err, k.assignmentFailure)
	}
	return k.observe(ctx)
}

func (k *kernel) awaitWorkers(ctx context.Context) error {
	tick := time.NewTicker(20 * time.Millisecond)
	defer tick.Stop()
	for {
		var active, parked int
		err := k.pool.QueryRow(ctx, `/* replay-observe */
			SELECT count(*) FILTER (WHERE state NOT IN ('completed','parked')), count(*) FILTER (WHERE state='parked')
			FROM queue_jobs WHERE kind = ANY($1)`,
			[]string{string(batch.KindCommit), string(batch.KindProject), batch.FollowupKind}).Scan(&active, &parked)
		if err != nil {
			return err
		}
		if parked > 0 {
			return errors.New("ordered replay work parked")
		}
		if active == 0 {
			return nil
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-tick.C:
		}
	}
}

var _ batch.ExternalAuthority = (*kernel)(nil)
var _ batchledger.AdmissionPolicy = (*kernel)(nil)
