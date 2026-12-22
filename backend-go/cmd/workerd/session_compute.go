package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"strconv"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type sessionGPU struct {
	logger      *slog.Logger
	queue       *queue.Store
	store       *sessionstore.Store
	objects     batchobjects.SessionObjects
	lease       time.Duration
	maxAttempts int
	language    languageGate
	vendorSlots *prometheus.GaugeVec
	slotSeconds *prometheus.CounterVec
}

func (s sessionGPU) Pull(ctx context.Context, request batch.PullRequest) ([]batchLeaseWire, error) {
	packed, err := s.store.ClaimGPU(ctx, request.Limit, request.BackfillSlots, request.MaxItemSeconds+0.5/16000, s.lease, s.attemptCap())
	if err != nil {
		return nil, err
	}
	leases := make([]batchLeaseWire, 0, len(packed))
	for _, held := range packed {
		chunk := held.Chunk
		var meta session.Metadata
		if err := json.Unmarshal(chunk.Metadata, &meta); err != nil {
			return nil, err
		}
		checkErr := s.checkJournalLease(ctx, held, meta)
		if errors.Is(checkErr, session.ErrDeleted) {
			continue
		}
		if checkErr != nil {
			return nil, checkErr
		}
		if meta.EngineEpoch < 1 {
			meta.EngineEpoch = 1
		}
		key := batch.UnitKey{OwnerID: chunk.UID, Epoch: meta.EngineEpoch, SegmentID: string(chunk.Key)}
		job, err := batch.NewJob(batch.Job{Kind: batch.KindComputeFresh, OwnerID: key.OwnerID, Epoch: key.Epoch, SegmentID: key.SegmentID})
		if err != nil {
			return nil, err
		}
		lease := batch.ExternalLease{Key: key, JobKey: job.Key, Token: held.Token, Attempt: held.Attempt, LeasedUntil: held.Until}
		leases = append(leases, wireBatchLease(batch.ComputeLease{Lease: lease, Unit: sessionUnit(chunk, key, meta),
			Operation: queue.OperationID(job.Key, "session-transcribe")}))
	}
	return leases, nil
}

func sessionUnit(c session.Chunk, key batch.UnitKey, m session.Metadata) batch.Unit {
	priority := rules.Recent
	if m.Fresh {
		priority = rules.Fresh
	}
	return batch.Unit{
		Key: key, Position: rules.Position{CaptureAt: c.CaptureStart, SegmentID: string(c.Key)},
		DurationSeconds: c.CaptureEnd - c.CaptureStart, Kind: rules.CaptureSpan, Priority: priority,
		FreshCapture: m.Fresh, Audio: batch.ObjectRef(c.Object), CustodyDeadline: c.ReceivedAt.Add(24 * time.Hour),
		PrivacyGeneration: m.PrivacyGeneration, RequiresAdmission: true, Route: rules.Parakeet, Funding: unitFunding(m.Funding),
		TargetConversationID: c.SessionID, Recognizer: "nvidia/parakeet-tdt-0.6b-v3", Language: m.Language, UntrustedCapture: m.UntrustedCapture,
	}
}

// unitFunding reports the admission decision to the GPU worker. The grant
// itself is decided by Store.Authorize; the worker only carries the label.
func unitFunding(funding session.Funding) rules.Funding {
	switch funding {
	case session.BYOKFunded:
		return rules.BYOK
	case session.PlatformFunded:
		return rules.Platform
	default:
		return rules.Platform
	}
}

func (s sessionGPU) Heartbeat(ctx context.Context, lease batch.ExternalLease) (batch.ExternalLease, error) {
	err := s.scoped(ctx, lease, func(a queue.Admitting, key session.IdempotencyKey, token string) error {
		var err error
		lease.LeasedUntil, err = s.store.Heartbeat(ctx, a, key, token, s.lease)
		return err
	})
	return lease, err
}

func (s sessionGPU) Authorize(ctx context.Context, lease batch.ExternalLease) (batch.ComputeGrant, error) {
	var grant batch.ComputeGrant
	err := s.scoped(ctx, lease, func(a queue.Admitting, key session.IdempotencyKey, token string) error {
		var err error
		grant.Allowed, err = s.store.Authorize(ctx, a, key, token)
		return err
	})
	return grant, err
}

func (s sessionGPU) Recheck(ctx context.Context, lease batch.ExternalLease) (batch.ComputeGrant, error) {
	var grant batch.ComputeGrant
	err := s.scoped(ctx, lease, func(a queue.Admitting, key session.IdempotencyKey, token string) error {
		var err error
		grant.Allowed, err = s.store.RecheckGPU(ctx, a, key, token)
		return err
	})
	return grant, err
}

func (s sessionGPU) scoped(ctx context.Context, lease batch.ExternalLease, fn func(queue.Admitting, session.IdempotencyKey, string) error) error {
	key := session.IdempotencyKey(lease.Key.SegmentID)
	if !sessionstore.ValidKey(key) || lease.Token <= 0 {
		return session.ErrLease
	}
	return s.queue.Tenant(ctx, lease.Key.OwnerID, func(sc *queue.Scope) error {
		return fn(sc.Admitting(), key, strconv.FormatInt(lease.Token, 10))
	})
}

func (s sessionGPU) Settle(ctx context.Context, report batch.Settlement) (batch.SettlementReceipt, error) {
	var receipt batch.SettlementReceipt
	err := s.scoped(ctx, report.Lease, func(a queue.Admitting, key session.IdempotencyKey, token string) error {
		if report.Action == rules.ComputeComplete {
			return s.complete(ctx, a, key, token, report, &receipt)
		}
		if report.Action == rules.ComputeFail {
			return s.fail(ctx, a, key, token, report.Evidence, &receipt)
		}
		return s.release(ctx, a, key, token, report, &receipt)
	})
	return receipt, err
}

func (s sessionGPU) fail(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, ev rules.ComputeEvidence, receipt *batch.SettlementReceipt) error {
	quarantine := ev.Quarantine || len(ev.WorkerFailure) > 0
	if ev.SpeechSeconds != nil || ev.VAD != nil {
		chunk, err := s.store.Lookup(ctx, a, key)
		if err != nil {
			return err
		}
		duration := chunk.CaptureEnd - chunk.CaptureStart
		hash := fmt.Sprintf("%x", sha256.Sum256([]byte(chunk.Object.URI)))
		if !rules.ValidVADObservation(rules.Unit{DurationSeconds: duration}, ev.SpeechSeconds, ev.VAD, hash) {
			return session.ErrInvalid
		}
		if ev.SpeechSeconds != nil && *ev.SpeechSeconds > 0 {
			moved, err := s.store.RecoverGPU(ctx, a, key, token, s.attemptCap(), quarantine, min(*ev.SpeechSeconds, duration))
			if err != nil {
				return err
			}
			if moved {
				receipt.Changed, receipt.Disposition = true, rules.ComputeRetry
				s.observeRecovery("batch", session.Modulate, "degraded")
				return nil
			}
		}
	}
	state, err := s.store.FailGPU(ctx, a, key, token, s.attemptCap(), quarantine)
	if err != nil {
		return err
	}
	receipt.Changed, receipt.Disposition = true, rules.ComputeRetry
	if state == session.Failed {
		s.store.ObserveGPUFailure()
		s.deadLetter(ctx, a, key, receipt)
	}
	return nil
}

func (s sessionGPU) release(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, report batch.Settlement, receipt *batch.SettlementReceipt) error {
	changed, err := s.store.Release(ctx, a, key, token, report.RetryAfter)
	if err == nil && !changed && report.Action == rules.ComputeDefer {
		changed, err = s.store.DeferAuthorizedGPU(ctx, a, key, token, report.RetryAfter)
	}
	if err != nil {
		return err
	}
	if changed {
		receipt.Changed, receipt.Disposition = true, rules.ComputeRetry
		if report.Action == rules.ComputeDefer {
			receipt.Disposition = rules.ComputeWait
		}
		return nil
	}
	if report.Action == rules.ComputeDefer {
		return session.ErrLease
	}
	changed, err = s.store.Settle(ctx, a, key, token, session.Result{Paid: true, Failed: true})
	if err != nil {
		return err
	}
	if !changed {
		return session.ErrLease
	}
	receipt.Changed = true
	s.deadLetter(ctx, a, key, receipt)
	return nil
}

func (s sessionGPU) deadLetter(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, receipt *batch.SettlementReceipt) {
	receipt.Disposition = rules.ComputeDeadLetter
	chunk, err := s.store.Lookup(ctx, a, key)
	if err == nil {
		err = s.objects.Delete(ctx, a, key, chunk.Object)
	}
	s.reportCleanup(err)
}

func (s sessionGPU) reportCleanup(err error) {
	// Cleanup follows durable settlement. The staging lifecycle covers leaks.
	if err != nil && s.logger != nil {
		s.logger.Warn("could not remove settled session objects")
	}
}

func (s sessionGPU) complete(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, report batch.Settlement, receipt *batch.SettlementReceipt) error {
	settled, err := s.store.SettlementState(ctx, a, key, token)
	if err != nil {
		return err
	}
	receipt.Disposition = rules.ComputeReplay
	if settled {
		return nil
	}
	chunk, err := s.store.Lookup(ctx, a, key)
	if err != nil {
		return err
	}
	var meta session.Metadata
	if len(chunk.Metadata) > 0 && json.Unmarshal(chunk.Metadata, &meta) != nil {
		return session.ErrInvalid
	}
	if err = s.store.JournalOpen(ctx, a, meta.JournalGeneration); err != nil {
		if errors.Is(err, session.ErrDeleted) {
			return s.fail(ctx, a, key, token, rules.ComputeEvidence{Quarantine: true}, receipt)
		}
		return err
	}
	wire := report.Result
	unit := sessionUnit(chunk, report.Lease.Key, session.Metadata{})
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(chunk.Object.URI)))
	if wire == nil || wire.Operation != queue.OperationID(report.Lease.JobKey, "session-transcribe") ||
		rules.ValidateComputeResult(unit, wire, hash) != nil {
		return session.ErrInvalid
	}
	ref := session.ObjectRef(wire.Object)
	raw, err := s.objects.OpenResult(ctx, a, key, ref)
	if err != nil {
		// A concurrent completion might have committed and deleted the result.
		if same, checkErr := s.store.SettlementState(ctx, a, key, token); checkErr == nil && same {
			return nil
		}
		return err
	}
	result, err := speechResult(raw, chunk.CaptureEnd-chunk.CaptureStart, wire)
	if err != nil {
		return err
	}
	result.Paid = true
	receipt.Changed, err = s.store.Settle(ctx, a, key, token, result)
	if err != nil {
		return err
	}
	if receipt.Changed {
		receipt.Disposition = rules.ComputeReady
	}
	s.reportCleanup(errors.Join(s.objects.Delete(ctx, a, key, chunk.Object), s.objects.DeleteResult(ctx, a, key, ref)))
	return nil
}

func absDifference(a, b float64) float64 { return max(a-b, b-a) }

func speechResult(raw []byte, duration float64, receipt *batch.ResultReceipt) (session.Result, error) {
	var payload struct {
		Audio  float64           `json:"audio_seconds"`
		Speech *float64          `json:"speech_seconds"`
		Words  []json.RawMessage `json:"words"`
	}
	if json.Unmarshal(raw, &payload) != nil || payload.Speech == nil || payload.Words == nil {
		return session.Result{}, session.ErrInvalid
	}
	speech := *payload.Speech
	if !(payload.Audio > 0 && absDifference(payload.Audio, duration) <= 0.1) ||
		!(speech >= 0 && speech <= payload.Audio && speech <= duration+1.0/16000) ||
		receipt.SpeechSeconds != nil && absDifference(*receipt.SpeechSeconds, speech) > 1.0/16000 {
		return session.Result{}, session.ErrInvalid
	}
	switch receipt.Outcome {
	case rules.Success:
		if speech > 0 && len(payload.Words) > 0 {
			return session.Result{SpeechSeconds: speech, Payload: raw}, nil
		}
	case rules.Silence:
		if speech == 0 && len(payload.Words) == 0 {
			return session.Result{}, nil
		}
	case rules.NoRecoverableSpeech:
		// Keep the acoustic observation in receipt validation. Empty recognition
		// contributes neither transcript nor speech usage.
		if len(payload.Words) == 0 {
			// Match the phone retention threshold in batch_pipeline_projection.
			return session.Result{SpeechDetectedNoText: speech >= 2}, nil
		}
	}
	return session.Result{}, session.ErrInvalid
}

func (s sessionGPU) attemptCap() int {
	if s.maxAttempts > 0 {
		return s.maxAttempts
	}
	return sessionstore.DefaultMaxAttempts
}

func (s sessionGPU) checkJournalLease(ctx context.Context, held sessionstore.Lease, meta session.Metadata) error {
	if meta.JournalGeneration == nil {
		return nil
	}
	return s.queue.Tenant(ctx, held.Chunk.UID, func(sc *queue.Scope) error {
		a := sc.Admitting()
		err := s.store.JournalOpen(ctx, a, meta.JournalGeneration)
		if errors.Is(err, session.ErrDeleted) {
			if _, failErr := s.store.FailGPU(ctx, a, held.Chunk.Key, held.Reservation(), s.attemptCap(), true); failErr != nil {
				return failErr
			}
		}
		return err
	})
}
