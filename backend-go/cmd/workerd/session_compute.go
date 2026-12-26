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

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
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
	routes      *routeCollector
	// shutdownCall replaces defaultShutdownCall in tests.
	shutdownCall time.Duration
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
			speech, err := s.measuredSpeech(ctx, a, key, report.Evidence)
			if err != nil {
				return err
			}
			return s.fail(ctx, a, key, token, report.Evidence.Quarantine || len(report.Evidence.WorkerFailure) > 0, speech, &receipt)
		}
		return s.release(ctx, a, key, token, report, &receipt)
	})
	return receipt, err
}

func (s sessionGPU) fail(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, quarantine bool, speech *float64, receipt *batch.SettlementReceipt) error {
	if done, err := s.handover(ctx, a, key, token, quarantine, speech, receipt); done || err != nil {
		return err
	}
	state, err := s.store.FailGPU(ctx, a, key, token, s.attemptCap(), quarantine, speech)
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
	if done, handErr := s.handover(ctx, a, key, token, true, nil, receipt); done || handErr != nil {
		return handErr
	}
	changed, err = s.store.Settle(ctx, a, key, token, session.Result{Paid: true, Failed: true, FailureReason: "released"})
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

// speechFloorSeconds matches SPEECH_FLOOR_SECONDS in
// backend/config/batch_language_recovery.py: less speech than this has nothing
// a second recognizer can transcribe.
const speechFloorSeconds = 1.0

// measuredSpeech is the speech a failure report measured in the chunk, or nil when
// it measured none that can be believed.
func (s sessionGPU) measuredSpeech(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, ev rules.ComputeEvidence) (speech *float64, err error) {
	if ev.SpeechSeconds == nil {
		return speech, nil
	}
	chunk, err := s.store.Lookup(ctx, a, key)
	if errors.Is(err, session.ErrAbsent) {
		return speech, nil
	}
	return rules.FailureSpeech(chunk.CaptureEnd-chunk.CaptureStart, ev, inputHash(chunk)), err
}

// inputHash names a chunk's audio as the GPU worker's receipts do.
func inputHash(c session.Chunk) string { return fmt.Sprintf("%x", sha256.Sum256([]byte(c.Object.URI))) }

// handover keeps a terminal GPU failure from losing speech. False leaves the
// ordinary failure path: the switch is off, the attempt may still retry, or the
// reservation or its conversation is gone.
func (s sessionGPU) handover(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, terminal bool, speech *float64, receipt *batch.SettlementReceipt) (bool, error) {
	if !s.store.SecondTranscriber {
		return false, nil
	}
	chunk, err := s.store.Lookup(ctx, a, key)
	if errors.Is(err, session.ErrAbsent) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	var meta session.Metadata
	if len(chunk.Metadata) > 0 && json.Unmarshal(chunk.Metadata, &meta) != nil {
		return false, session.ErrInvalid
	}
	if err = s.store.JournalOpen(ctx, a, meta.JournalGeneration); err != nil {
		if errors.Is(err, session.ErrDeleted) {
			return false, nil
		}
		return false, err
	}
	duration := chunk.CaptureEnd - chunk.CaptureStart
	// Without a measure of its own this attempt says nothing about silence, whatever earlier ones heard.
	known := rules.MaxMeasuredSpeech(meta.SpeechHeard(chunk.Object), speech)
	silent := speech != nil && rules.VendorSkipsSpeech(known, speechFloorSeconds)
	var spans []session.SpeechSpan
	if !silent {
		// The worker reports how much speech, not where. Without a measure the
		// vendor decides over the whole chunk.
		seconds := duration
		if speech != nil {
			seconds = min(*known, duration)
		}
		spans = []session.SpeechSpan{{End: seconds}}
	}
	changed, err := s.store.HandoverGPU(ctx, a, key, token, s.attemptCap(), terminal, spans)
	if !changed || err != nil {
		return false, err
	}
	receipt.Changed, receipt.Disposition = true, rules.ComputeRetry
	if silent {
		// The GPU worker rejects result_ready as the answer to a failure report.
		receipt.Disposition = rules.ComputeDeadLetter
		s.reportCleanup(s.releaseStaged(ctx, a, chunk))
	}
	return true, nil
}

func (s sessionGPU) deadLetter(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, receipt *batch.SettlementReceipt) {
	receipt.Disposition = rules.ComputeDeadLetter
	chunk, err := s.store.Lookup(ctx, a, key)
	if err == nil {
		err = s.releaseStaged(ctx, a, chunk)
	}
	s.reportCleanup(err)
}

// releaseStaged decides what happens to a settled chunk's source audio. It is the
// only server copy, so it stays until the staging lifecycle or a privacy purge
// removes it. A revoked journal still loses it at once.
func (s sessionGPU) releaseStaged(ctx context.Context, a queue.Admitting, c session.Chunk) error {
	if s.store.KeepStagedAudio {
		var meta session.Metadata
		if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
			return session.ErrInvalid
		}
		if err := s.store.JournalOpen(ctx, a, meta.JournalGeneration); !errors.Is(err, session.ErrDeleted) {
			return err
		}
	}
	return s.objects.Delete(ctx, a, c.Key, c.Object)
}

func (s sessionGPU) reportCleanup(err error) {
	// Cleanup follows durable settlement. The staging lifecycle covers leaks.
	if err != nil && s.logger != nil {
		s.logger.Warn("could not remove settled session objects")
	}
}

func validCompletion(wire *batch.ResultReceipt) bool {
	return wire != nil && (wire.Outcome == rules.Success || wire.Outcome == rules.Silence || wire.Outcome == rules.NoRecoverableSpeech)
}

func (s sessionGPU) complete(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, report batch.Settlement, receipt *batch.SettlementReceipt) error {
	wire := report.Result
	if !validCompletion(wire) {
		return session.ErrInvalid
	}
	transcript := wire.Outcome == rules.Success
	settled, err := s.store.SettlementState(ctx, a, key, token, transcript)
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
			return s.fail(ctx, a, key, token, true, nil, receipt)
		}
		return err
	}
	unit := sessionUnit(chunk, report.Lease.Key, session.Metadata{})
	if wire.Operation != queue.OperationID(report.Lease.JobKey, "session-transcribe") ||
		rules.ValidateComputeResult(unit, wire, inputHash(chunk)) != nil {
		return session.ErrInvalid
	}
	ref := session.ObjectRef(wire.Object)
	raw, err := s.objects.OpenResult(ctx, a, key, ref)
	if err != nil {
		// A concurrent completion might have committed and deleted the result.
		same, checkErr := s.store.SettlementState(ctx, a, key, token, transcript)
		if same || errors.Is(checkErr, session.ErrLease) {
			return checkErr
		}
		return err
	}
	result, err := publishableResult(raw, chunk, wire)
	if err != nil {
		return err
	}
	moved, err := s.askVendor(ctx, a, key, token, wire, meta.SpeechHeard(chunk.Object), receipt)
	if moved || err != nil {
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
	s.reportCleanup(errors.Join(s.releaseStaged(ctx, a, chunk), s.objects.DeleteResult(ctx, a, key, ref)))
	return nil
}

// deniesSpeech reports whether an attempt heard no speech where an earlier one did.
func deniesSpeech(earlier, now *float64) bool {
	return earlier != nil && *earlier >= speechFloorSeconds && (now == nil || *now < speechFloorSeconds)
}

// askVendor lets a vendor decide over the whole chunk instead of taking a result without
// words that denies the speech an earlier attempt heard.
func (s sessionGPU) askVendor(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, wire *batch.ResultReceipt, earlier *float64, receipt *batch.SettlementReceipt) (bool, error) {
	if wire.Outcome == rules.Success || !deniesSpeech(earlier, wire.SpeechSeconds) {
		return false, nil
	}
	moved, err := s.handover(ctx, a, key, token, true, nil, receipt)
	if moved {
		receipt.Disposition = rules.ComputeReady // The only answers to a result are this one and a replay.
		s.reportCleanup(s.objects.DeleteResult(ctx, a, key, session.ObjectRef(wire.Object)))
	}
	return moved, err
}

func publishableResult(raw []byte, c session.Chunk, receipt *batch.ResultReceipt) (session.Result, error) {
	result, err := speechResult(raw, c.CaptureEnd-c.CaptureStart, receipt)
	if err != nil {
		return result, err
	}
	return result, publishable(c, result)
}

// publishable refuses a transcript that publication could not read back.
func publishable(c session.Chunk, result session.Result) error {
	if result.Payload == nil {
		return nil
	}
	c.Result, c.SpeechSeconds = result.Payload, result.SpeechSeconds
	if batchconv.CheckResult(c) != nil {
		return session.ErrInvalid
	}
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
			if _, failErr := s.store.FailGPU(ctx, a, held.Chunk.Key, held.Reservation(), s.attemptCap(), true, nil); failErr != nil {
				return failErr
			}
		}
		return err
	})
}
