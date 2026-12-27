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
	logger       *slog.Logger
	queue        *queue.Store
	store        *sessionstore.Store
	objects      batchobjects.SessionObjects
	lease        time.Duration
	maxAttempts  int
	language     languageGate
	emptyRetries *prometheus.CounterVec
	vendorSlots  *prometheus.GaugeVec
	slotSeconds  *prometheus.CounterVec
	routes       *routeCollector
	// shutdownCall replaces defaultShutdownCall in tests.
	shutdownCall time.Duration
}

const serverTextCheckTimeout = 5 * time.Second

func (s sessionGPU) Pull(ctx context.Context, request batch.PullRequest) ([]batchLeaseWire, error) {
	packed, err := s.store.ClaimGPU(ctx, request.Limit, request.BackfillSlots, request.MaxItemSeconds+0.5/16000, s.lease, s.attemptCap())
	if err != nil || len(packed) == 0 {
		return nil, err
	}
	if waiting, checkErr := s.waitsForServerText(ctx, packed); waiting || checkErr != nil {
		return nil, checkErr
	}
	leases, unreadable, err := deliverSessionLeases(packed)
	if err != nil {
		return nil, errors.Join(err, s.undeliver(ctx, packed, unreadable))
	}
	return leases, nil
}

// undeliverDelay lets other owners' work go first when a chunk is invalid.
const undeliverDelay = 5 * time.Second

// undeliver gives a failed pull's reservations back with their attempts. Only the unreadable
// one stays charged: it never heals, so the attempt cap must end it. The request may be over.
func (s sessionGPU) undeliver(ctx context.Context, packed []sessionstore.Lease, unreadable session.IdempotencyKey) error {
	cleanup, cancel := context.WithTimeout(context.WithoutCancel(ctx), 4*time.Second)
	defer cancel()
	var failed error
	for _, held := range packed {
		give := s.store.Undeliver
		if held.Chunk.Key == unreadable {
			give = s.store.Release
		}
		failed = errors.Join(failed, s.queue.Tenant(cleanup, held.Chunk.UID, func(sc *queue.Scope) error {
			_, err := give(cleanup, sc.Admitting(), held.Chunk.Key, held.Reservation(), undeliverDelay)
			return err
		}))
	}
	return failed
}

// deliverSessionLeases checks each reservation and builds its lease. unreadable names the chunk whose own
// stored fields stopped the pull.
func deliverSessionLeases(packed []sessionstore.Lease) (leases []batchLeaseWire, unreadable session.IdempotencyKey, err error) {
	leases = make([]batchLeaseWire, 0, len(packed))
	for _, held := range packed {
		chunk := held.Chunk
		var meta session.Metadata
		if err := json.Unmarshal(chunk.Metadata, &meta); err != nil {
			return nil, chunk.Key, err
		}
		if meta.JournalGeneration != nil {
			return nil, chunk.Key, session.ErrInvalid
		}
		if meta.EngineEpoch < 1 {
			meta.EngineEpoch = 1
		}
		key := batch.UnitKey{OwnerID: chunk.UID, Epoch: meta.EngineEpoch, SegmentID: string(chunk.Key)}
		job, err := batch.NewJob(batch.Job{Kind: batch.KindComputeFresh, OwnerID: key.OwnerID, Epoch: key.Epoch, SegmentID: key.SegmentID})
		if err != nil {
			return nil, chunk.Key, err
		}
		lease := batch.ExternalLease{Key: key, JobKey: job.Key, Token: held.Token, Attempt: held.Attempt, LeasedUntil: held.Until}
		leases = append(leases, wireBatchLease(batch.ComputeLease{Lease: lease, Unit: sessionUnit(chunk, key, meta),
			Operation: queue.OperationID(job.Key, "session-transcribe")}))
	}
	return leases, "", nil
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
			return s.fail(ctx, a, key, token, report.Evidence.Quarantine || len(report.Evidence.WorkerFailure) > 0, measuredSpeech(report.Evidence), &receipt)
		}
		return s.release(ctx, a, key, token, report, &receipt)
	})
	return receipt, err
}

func (s sessionGPU) fail(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, quarantine bool, speech *float64, receipt *batch.SettlementReceipt) error {
	if done, err := s.handover(ctx, a, key, token, quarantine, speech, receipt); done || err != nil {
		return err
	}
	state, err := s.store.FailMeasuredGPU(ctx, a, key, token, s.attemptCap(), quarantine, speech)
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
		speech := measuredSpeech(report.Evidence)
		changed, err = s.store.DeferMeasuredGPU(ctx, a, key, token, report.RetryAfter, speech != nil && *speech > 0)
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

// measuredSpeech is the most speech the GPU worker's VAD evidence reports, or
// nil when it reports none.
func measuredSpeech(ev rules.ComputeEvidence) *float64 {
	speech := ev.SpeechSeconds
	if ev.VAD != nil {
		if seconds := float64(ev.VAD.SpeechSamples) / 16000; speech == nil || seconds > *speech {
			speech = &seconds
		}
	}
	return speech
}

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
	if meta.JournalGeneration != nil {
		return false, session.ErrInvalid
	}
	duration := chunk.CaptureEnd - chunk.CaptureStart
	if speech != nil && !(*speech >= 0 && *speech <= duration+0.1) {
		speech = nil
	}
	silent := rules.VendorSkipsSpeech(speech, speechFloorSeconds)
	var spans []session.SpeechSpan
	if !silent {
		// The worker reports how much speech, not where. Without a measure the
		// vendor decides over the whole chunk.
		seconds := duration
		if speech != nil {
			seconds = min(*speech, duration)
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
		// A final failure leaves a native Finish unresolved, even at zero seconds.
		if !s.store.FinishUnavailable || chunk.Kind != session.NativeRecord {
			s.reportCleanup(s.releaseStaged(ctx, a, chunk))
		}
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
// removes it.
func (s sessionGPU) releaseStaged(ctx context.Context, a queue.Admitting, c session.Chunk) error {
	if s.store.KeepStagedAudio {
		return nil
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
	if meta.JournalGeneration != nil {
		return session.ErrInvalid
	}
	unit := sessionUnit(chunk, report.Lease.Key, session.Metadata{})
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(chunk.Object.URI)))
	if wire.Operation != queue.OperationID(report.Lease.JobKey, "session-transcribe") ||
		rules.ValidateComputeResult(unit, wire, hash) != nil {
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
	result, err := speechResult(raw, chunk.CaptureEnd-chunk.CaptureStart, wire)
	if err == nil {
		err = publishable(chunk, result)
	}
	if err != nil {
		return err
	}
	return s.commitGPU(ctx, a, chunk, token, wire, result, receipt)
}

func (s sessionGPU) commitGPU(ctx context.Context, a queue.Admitting, chunk session.Chunk, token string, wire *batch.ResultReceipt, result session.Result, receipt *batch.SettlementReceipt) error {
	key, ref := chunk.Key, session.ObjectRef(wire.Object)
	var err error
	result.Paid = true
	result.GPUHeard = result.SpeechDetectedNoText || (wire.SpeechSeconds != nil && *wire.SpeechSeconds >= firstEmptySeconds) || (wire.VAD != nil && wire.VAD.SpeechSamples >= firstEmptySeconds*16000)
	var retry string
	receipt.Changed, retry, err = s.store.SettleWithRetry(ctx, a, key, token, result)
	if err != nil {
		return err
	}
	if !receipt.Changed {
		// The staged response is ours even when the settlement lost the race.
		s.reportCleanup(s.objects.DeleteResult(ctx, a, key, ref))
		return nil
	}
	receipt.Disposition = rules.ComputeReady
	if retry != "" {
		if retry != "first" && s.emptyRetries != nil {
			s.emptyRetries.WithLabelValues(string(chunk.Route), retry).Inc()
		}
		// Only the empty result is disposable. Privacy purges and the source
		// object's existing retention policy still apply.
		s.reportCleanup(s.objects.DeleteResult(ctx, a, key, ref))
		return nil
	}
	s.reportCleanup(errors.Join(s.releaseStaged(ctx, a, chunk), s.objects.DeleteResult(ctx, a, key, ref)))
	return nil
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

const firstEmptySeconds = 2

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
			return session.Result{SpeechDetectedNoText: speech >= firstEmptySeconds}, nil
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

// waitsForServerText puts a claim back when its owner's sound may not be recognised.
// A claim holds one session, so all of its leases have one owner. The claim is already saved, so the
// worker giving up on this pull must not end the check: the chunks would stay reserved with nobody on them.
func (s sessionGPU) waitsForServerText(ctx context.Context, packed []sessionstore.Lease) (waits bool, err error) {
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), serverTextCheckTimeout)
	defer cancel()
	err = s.queue.Tenant(ctx, packed[0].Chunk.UID, func(sc *queue.Scope) error {
		a := sc.Admitting()
		cause := s.store.CheckServerText(ctx, a, "gpu")
		if cause == nil {
			return nil
		}
		waits = true
		return s.store.HoldGPU(ctx, a, packed, cause)
	})
	return waits, err
}
