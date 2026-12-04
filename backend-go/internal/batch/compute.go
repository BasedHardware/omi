package batch

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// ComputeIntake loads the frozen upload and accounting facts for GPU policy.
type ComputeIntake interface {
	ComputePolicyFacts(ctx context.Context, a queue.Admitting, lease ExternalLease) (ComputePolicyRequest, Authority, error)
}

// ComputeClaim records the new lease and any expired predecessor still owed
// a disposition. Attempt counts batch attempts, including charged releases.
type ComputeClaim struct {
	Attempt int
	Expired *rules.ComputeInput
}

// ComputeClaimHistory binds a queue-issued token to the batch attempt ledger.
// It returns the previous expired claim until its transition is committed. The
// queue expiry flag is a hint; an ordinary PQ1 takeover can omit it.
type ComputeClaimHistory interface {
	ObserveComputeClaim(ctx context.Context, a queue.Admitting, lease ExternalLease, queueExpired bool) (ComputeClaim, error)
}

// ExternalAuthority verifies the current pin, generation and relevant subjects.
type ExternalAuthority interface {
	CheckExternal(ctx context.Context, a queue.Admitting, authority Authority) error
	CheckExternalResult(ctx context.Context, a queue.Admitting, authority Authority, result ResultReceipt) error
}

// Compute coordinates the GPU protocol. The composition root claims from PQ1
// without a tenant scope, then passes each claim to Delivered.
type Compute struct {
	Queue   *queue.Store
	Leases  ExternalLeases
	Units   ComputeStore
	History ComputeClaimHistory
	Intake  ComputeIntake
	Ledger  ExternalAuthority
	Policy  ComputePolicy
}

// ClaimGPU attempts one global claim. The caller owns the bounded empty-pull
// wait and calls Delivered on each returned claim, even when a later claim fails.
func (s Compute) ClaimGPU(ctx context.Context, request PullRequest) ([]queue.Leased, error) {
	if request.Limit < 1 || request.Limit > 32 || request.BackfillSlots < 0 || request.BackfillSlots > request.Limit ||
		math.IsNaN(request.MaxItemSeconds) || request.MaxItemSeconds <= 0 || request.MaxItemSeconds > 7200 ||
		request.Wait < 0 || request.Wait > time.Second {
		return nil, queue.ErrState
	}
	if request.MaxItemSeconds < 7200 {
		// PQ1 cannot apply a duration predicate before spending a claim.
		return nil, ErrExternalDurationFilter
	}
	fresh, err := s.Queue.LeaseExternal(ctx, []string{string(KindComputeFresh)}, request.Limit)
	if err != nil {
		return fresh, err
	}
	remaining := min(request.Limit-len(fresh), request.BackfillSlots)
	recent, err := s.Queue.LeaseExternal(ctx, []string{string(KindComputeRecent)}, remaining)
	fresh = append(fresh, recent...)
	if err != nil {
		return fresh, err
	}
	deep, err := s.Queue.LeaseExternal(ctx, []string{string(KindComputeDeep)}, remaining-len(recent))
	return append(fresh, deep...), err
}

// InvalidComputeReport identifies semantic worker evidence failures.
type InvalidComputeReport struct{ Err error }

func (e *InvalidComputeReport) Error() string {
	return "batch: invalid compute report: " + e.Err.Error()
}
func (e *InvalidComputeReport) Unwrap() error { return e.Err }

// ErrExternalDurationFilter means the queue cannot prefilter a narrow GPU pool.
var ErrExternalDurationFilter = errors.New("batch: external duration filter unavailable")

// Delivered verifies a claim issued by LeaseExternal and loads the staged input.
func (s Compute) Delivered(ctx context.Context, claim queue.Leased) (ComputeLease, error) {
	job, decodeErr := DecodeJob(claim.Job)
	if decodeErr != nil || !gpuKind(job.Kind) || claim.Initializing ||
		(claim.ReconcileCause != nil && *claim.ReconcileCause != queue.CauseLeaseExpired) {
		return ComputeLease{}, queue.ErrState
	}
	lease := ExternalLease{
		Key:    UnitKey{OwnerID: job.OwnerID, Epoch: job.Epoch, SegmentID: job.SegmentID},
		JobKey: claim.Key, Token: claim.Token, Attempt: claim.Attempts,
	}
	var delivered ComputeLease
	scopeErr := s.Queue.Tenant(ctx, job.OwnerID, func(sc *queue.Scope) error {
		a := sc.Admitting()
		input, err := s.inspect(ctx, a, lease)
		if err != nil {
			return err
		}
		if !liveExternal(input, lease) || job.Kind != computeKind(input.Unit) {
			return queue.ErrLease
		}
		if _, _, factsErr := s.externalFacts(ctx, a, lease, input.Unit); factsErr != nil {
			return factsErr
		}
		lease.LeasedUntil = input.LeaseUntil
		history, err := s.History.ObserveComputeClaim(ctx, a, lease, claim.ReconcileCause != nil)
		if err != nil {
			return err
		}
		if history.Expired != nil {
			return s.settleReclaimed(ctx, a, lease, input, *history.Expired)
		}
		if history.Attempt <= 0 {
			return queue.ErrState
		}
		lease.Attempt = history.Attempt
		delivered = ComputeLease{Lease: lease, Unit: input.Unit, Operation: queue.OperationID(lease.JobKey, StepCompute)}
		return nil
	})
	return delivered, scopeErr
}

// ErrComputeReconciled tells the pull caller that the new claim was consumed
// by settling its expired predecessor before any compute could start.
var ErrComputeReconciled = errors.New("batch: expired compute lease reconciled")

func (s Compute) settleReclaimed(ctx context.Context, a queue.Admitting, lease ExternalLease, current, expired rules.ComputeInput) error {
	if expired.CurrentToken <= 0 || expired.CurrentToken >= lease.Token || expired.Unit.Key != current.Unit.Key {
		return queue.ErrState
	}
	// The history read observes expiry under the current queue row lock.
	// An earlier claim read may precede that observation.
	expired.Token, expired.Action = expired.CurrentToken, rules.ComputeExpire
	decision, err := rules.DecideCompute(expired, uriDigest(current.Unit.Audio.URI))
	if err != nil {
		return err
	}
	outcome, err := computeOutcome(expired, decision)
	if err != nil {
		return err
	}
	report := Settlement{Lease: lease, Action: rules.ComputeExpire}
	if _, err := s.Leases.SettleExternal(ctx, a, report, decision, outcome); err != nil {
		return err
	}
	return ErrComputeReconciled
}

// Heartbeat extends only the current token under its tenant scope.
func (s Compute) Heartbeat(ctx context.Context, lease ExternalLease) (ExternalLease, error) {
	var renewed ExternalLease
	err := s.Queue.Tenant(ctx, lease.Key.OwnerID, func(sc *queue.Scope) error {
		a := sc.Admitting()
		input, err := s.inspect(ctx, a, lease)
		if err != nil {
			return err
		}
		if !liveExternal(input, lease) {
			return queue.ErrLease
		}
		if _, _, factsErr := s.externalFacts(ctx, a, lease, input.Unit); factsErr != nil {
			return factsErr
		}
		renewed, err = s.Leases.RenewExternal(ctx, a, lease)
		return err
	})
	return renewed, err
}

// Authorize obtains an allowance decision and seals it to the exact live token.
// A missing or negative decision grants no authority.
func (s Compute) Authorize(ctx context.Context, lease ExternalLease) (ComputeGrant, error) {
	var grant ComputeGrant
	err := s.Queue.Tenant(ctx, lease.Key.OwnerID, func(sc *queue.Scope) error {
		var err error
		grant, err = s.authorize(ctx, sc.Admitting(), lease)
		return err
	})
	if err != nil {
		return ComputeGrant{}, err
	}
	return grant, nil
}

func (s Compute) authorize(ctx context.Context, a queue.Admitting, lease ExternalLease) (ComputeGrant, error) {
	in, err := s.inspect(ctx, a, lease)
	if err != nil {
		return ComputeGrant{}, err
	}
	if !liveExternal(in, lease) {
		return ComputeGrant{}, queue.ErrLease
	}
	request, authority, err := s.externalFacts(ctx, a, lease, in.Unit)
	if err != nil {
		return ComputeGrant{}, err
	}
	lease.LeasedUntil = in.LeaseUntil
	lease.Attempt = in.Attempt
	request.Lease = ComputeLease{Lease: lease, Unit: in.Unit, Operation: queue.OperationID(lease.JobKey, StepCompute)}
	grant, err := s.Policy.Authorize(ctx, a, request)
	if err != nil || !grant.Allowed {
		return grant, err
	}
	if err := s.Ledger.CheckExternal(ctx, a, authority); err != nil {
		return ComputeGrant{}, err
	}
	if err := s.Units.Grant(ctx, a, lease, grant); err != nil {
		return ComputeGrant{}, err
	}
	return grant, nil
}

// Settle checks the server-owned lease and runs the pure B11–B13 decision.
func (s Compute) Settle(ctx context.Context, report Settlement) (SettlementReceipt, error) {
	var receipt SettlementReceipt
	err := s.Queue.Tenant(ctx, report.Lease.Key.OwnerID, func(sc *queue.Scope) error {
		var err error
		receipt, err = s.settle(ctx, sc.Admitting(), report)
		return err
	})
	return receipt, err
}

func (s Compute) settle(ctx context.Context, a queue.Admitting, report Settlement) (SettlementReceipt, error) {
	if report.Action == rules.ComputeExpire {
		return SettlementReceipt{}, queue.ErrState
	}
	input, err := s.inspect(ctx, a, report.Lease)
	if err != nil {
		return SettlementReceipt{}, err
	}
	_, authority, err := s.externalFacts(ctx, a, report.Lease, input.Unit)
	if err != nil {
		return SettlementReceipt{}, err
	}
	decision, err := decideExternal(input, report)
	if err != nil {
		return SettlementReceipt{Disposition: decision.Disposition}, err
	}
	if decision.Disposition == rules.ComputeReplay {
		return SettlementReceipt{Disposition: rules.ComputeReplay}, nil
	}
	outcome, err := computeOutcome(input, decision)
	if err != nil {
		return SettlementReceipt{Disposition: decision.Disposition}, err
	}
	if decision.Disposition == rules.ComputeReady {
		if checkErr := s.Ledger.CheckExternalResult(ctx, a, authority, *decision.Result); checkErr != nil {
			return SettlementReceipt{}, checkErr
		}
	}
	receipt, err := s.Leases.SettleExternal(ctx, a, report, decision, outcome)
	if errors.Is(err, queue.ErrLease) && report.Action == rules.ComputeComplete {
		return s.externalReplay(ctx, a, report)
	}
	return receipt, err
}

func (s Compute) externalReplay(ctx context.Context, a queue.Admitting, report Settlement) (SettlementReceipt, error) {
	input, err := s.inspect(ctx, a, report.Lease)
	if err != nil {
		return SettlementReceipt{}, err
	}
	decision, err := decideExternal(input, report)
	if err == nil && decision.Disposition == rules.ComputeReplay {
		return SettlementReceipt{Disposition: rules.ComputeReplay}, nil
	}
	return SettlementReceipt{Disposition: rules.ComputeStale}, queue.ErrLease
}

func decideExternal(input rules.ComputeInput, report Settlement) (rules.ComputeDecision, error) {
	input.Action, input.Token = report.Action, report.Lease.Token
	input.Result, input.Evidence = report.Result, report.Evidence
	input.HeldReason, input.AdmissionRefused = report.HeldReason, report.AdmissionRefused
	input.RetryAfter = report.RetryAfter
	if report.Action == rules.ComputeDefer && input.RetryAfter == 0 {
		input.RetryAfter = 30 * time.Second
	}
	if report.Result != nil && report.Result.Operation != queue.OperationID(report.Lease.JobKey, StepCompute) {
		return rules.ComputeDecision{Disposition: rules.ComputeStale}, queue.ErrLease
	}
	decision, err := rules.DecideCompute(input, uriDigest(input.Unit.Audio.URI))
	if err != nil {
		return decision, &InvalidComputeReport{Err: err}
	}
	return decision, nil
}

func (s Compute) externalFacts(ctx context.Context, a queue.Admitting, lease ExternalLease, unit Unit) (ComputePolicyRequest, Authority, error) {
	request, authority, err := s.Intake.ComputePolicyFacts(ctx, a, lease)
	if err != nil {
		return ComputePolicyRequest{}, Authority{}, err
	}
	if !unitAuthority(unit, authority) || request.ContentID != authority.ContentID ||
		math.IsNaN(request.TotalAudioSeconds) || math.IsInf(request.TotalAudioSeconds, 0) ||
		request.TotalAudioSeconds < unit.DurationSeconds {
		return ComputePolicyRequest{}, Authority{}, queue.ErrState
	}
	if err := s.Ledger.CheckExternal(ctx, a, authority); err != nil {
		return ComputePolicyRequest{}, Authority{}, err
	}
	return request, authority, nil
}

func (s Compute) inspect(ctx context.Context, a queue.Admitting, lease ExternalLease) (rules.ComputeInput, error) {
	input, err := s.Leases.InspectExternal(ctx, a, lease)
	if err != nil {
		return rules.ComputeInput{}, err
	}
	kind := computeKind(input.Unit)
	if !gpuKind(kind) || input.Unit.Route != rules.Parakeet || input.Unit.Key != lease.Key || a.Tenant() != lease.Key.OwnerID {
		return rules.ComputeInput{}, queue.ErrLease
	}
	if !matchesJobKey(lease.Key, kind, lease.JobKey) {
		return rules.ComputeInput{}, queue.ErrLease
	}
	return input, nil
}

func gpuKind(kind Kind) bool {
	return kind == KindComputeFresh || kind == KindComputeRecent || kind == KindComputeDeep
}

func liveExternal(input rules.ComputeInput, lease ExternalLease) bool {
	return lease.Token > 0 && lease.Token == input.CurrentToken && input.Now.Before(input.LeaseUntil)
}

func unitAuthority(unit Unit, a Authority) bool {
	if a.Owner.ID != unit.Key.OwnerID || a.Owner.Epoch != unit.Key.Epoch || a.UploadID != unit.UploadID ||
		a.ContentID == "" || a.PrivacyGeneration != unit.PrivacyGeneration {
		return false
	}
	ids := append([]string{unit.TargetConversationID, unit.CaptureSourceID}, unit.SourceConversationIDs...)
	for _, id := range ids {
		if id != "" && !slices.Contains(a.ConversationIDs, id) {
			return false
		}
	}
	return true
}

func computeOutcome(input rules.ComputeInput, decision rules.ComputeDecision) (queue.Outcome, error) {
	delay := decision.DueAt.Sub(input.Now)
	switch decision.Disposition {
	case rules.ComputeReady:
		if decision.Result == nil {
			return nil, queue.ErrState
		}
		return computeDone(input.Unit, *decision.Result)
	case rules.ComputeWait, rules.ComputeRetry:
		// The batch transition preserves the attempt unless the rule explicitly
		// refunds it. Yield schedules the due time without the queue's retry cap.
		return queue.Yield(CauseStepFailed, max(time.Microsecond, delay)), nil
	case rules.ComputeQuarantine, rules.ComputeDeadLetter:
		return queue.DoneWith(CauseStepFailed), nil
	case rules.ComputeReplay:
		return nil, queue.ErrState
	case rules.ComputeStale:
		return nil, queue.ErrLease
	}
	return nil, queue.ErrState
}

func uriDigest(uri string) string {
	hash := sha256.Sum256([]byte(uri))
	return hex.EncodeToString(hash[:])
}

func computeDone(unit Unit, result ResultReceipt) (queue.Outcome, error) {
	next, err := NewJob(Job{
		Kind: KindCommit, OwnerID: unit.Key.OwnerID, Epoch: unit.Key.Epoch,
		SegmentID: unit.Key.SegmentID, UploadID: unit.UploadID, CommitReceipt: &result,
	})
	if err != nil {
		return nil, err
	}
	checkpoint, err := json.Marshal(storeReceipt(result))
	if err != nil {
		return nil, fmt.Errorf("encode compute receipt: %w", err)
	}
	return queue.DoneThen(StepSettled, checkpoint, next), nil
}

// ExternalSnapshot reads batch facts and the authoritative queue lease together.
type ExternalSnapshot interface {
	InspectExternal(ctx context.Context, a queue.Admitting, lease ExternalLease) (rules.ComputeInput, error)
}

// ExternalTransition persists the decision and settles the queue token atomically.
// A retry or voluntary release keeps the charged batch attempt even though the
// queue yield refunds its own scheduling attempt. Expire settles the new token
// against the persisted predecessor and does not charge for undispatched work.
type ExternalTransition interface {
	SettleExternal(ctx context.Context, a queue.Admitting, report Settlement, decision rules.ComputeDecision, outcome queue.Outcome) (SettlementReceipt, error)
}

// QueueExternal bridges family snapshots and transitions to PQ1. CheckpointOnly
// supports isolated tests in which the queue is the entire result authority.
type QueueExternal struct {
	Queue *queue.Store
	ExternalSnapshot
	Transitions    ExternalTransition
	CheckpointOnly bool
}

// RenewExternal asks PQ1 to renew and reads the database-stamped new deadline.
func (q QueueExternal) RenewExternal(ctx context.Context, a queue.Admitting, lease ExternalLease) (ExternalLease, error) {
	if err := checkExternalScope(a, lease); err != nil {
		return ExternalLease{}, err
	}
	if err := q.Queue.RenewExternal(ctx, lease.JobKey, lease.Token); err != nil {
		return ExternalLease{}, err
	}
	input, err := q.InspectExternal(ctx, a, lease)
	if err != nil {
		return ExternalLease{}, err
	}
	if !liveExternal(input, lease) {
		return ExternalLease{}, queue.ErrLease
	}
	lease.LeasedUntil = input.LeaseUntil
	lease.Attempt = input.Attempt
	return lease, nil
}

// SettleExternal publishes a result with its successor, or delegates a
// transition with additional batch-row facts to the transactional store.
func (q QueueExternal) SettleExternal(ctx context.Context, a queue.Admitting, report Settlement, decision rules.ComputeDecision, outcome queue.Outcome) (SettlementReceipt, error) {
	if err := checkExternalScope(a, report.Lease); err != nil {
		return SettlementReceipt{}, err
	}
	if q.Transitions != nil {
		return q.Transitions.SettleExternal(ctx, a, report, decision, outcome)
	}
	if !q.CheckpointOnly || decision.Disposition != rules.ComputeReady {
		return SettlementReceipt{}, ErrExternalTransition
	}
	settleCtx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	if err := q.Queue.SettleExternal(settleCtx, report.Lease.JobKey, report.Lease.Token, outcome); err != nil {
		return SettlementReceipt{}, err
	}
	return SettlementReceipt{Disposition: decision.Disposition, Changed: true}, nil
}

// ErrExternalTransition indicates that a transition needs the batch transaction adapter.
var ErrExternalTransition = errors.New("batch: atomic external transition unavailable")

func checkExternalScope(a queue.Admitting, lease ExternalLease) error {
	if err := a.Err(); err != nil {
		return err
	}
	if a.Tenant() != lease.Key.OwnerID || lease.Token <= 0 || !matchesJobKey(lease.Key, KindComputeFresh, lease.JobKey) {
		return queue.ErrLease
	}
	return nil
}

func matchesJobKey(key UnitKey, kind Kind, jobKey string) bool {
	job, err := NewJob(Job{Kind: kind, OwnerID: key.OwnerID, Epoch: key.Epoch, SegmentID: key.SegmentID})
	return err == nil && job.Key == jobKey
}
