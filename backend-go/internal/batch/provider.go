package batch

import (
	"context"
	"errors"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	providerUnresolved = "paid_unresolved"
	providerDenied     = "provider_policy_denied"
	providerRetry      = time.Minute
)

// ProviderState loads the frozen input and tracks held custody independently
// of the retry schedule. A paid lookup must verify the frozen service and unit.
type ProviderState interface {
	ProviderUnit(ctx context.Context, g queue.Guarded, key UnitKey) (Unit, Authority, error)
	LookupPaid(ctx context.Context, g queue.Guarded, request PaidRequest) (PaidOperation, bool, error)
	HoldProvider(ctx context.Context, g queue.Guarded, request PaidRequest, reason string) error
}

// PaidAuthority checks the live pin, generation and applicable tombstones.
type PaidAuthority interface {
	CheckPaid(ctx context.Context, g queue.Guarded, authority Authority) error
}

// ProviderWorker is the local paid STT handler. A durable reservation grants
// at most one submission, only to the frozen service and operation.
type ProviderWorker struct {
	Queue  *queue.Store
	State  ProviderState
	Ledger PaidLedger
	Vendor Provider
	Policy ComputePolicy
	Fence  PaidAuthority
}

type providerProgress struct {
	unit          Unit
	receipt       *ResultReceipt
	hold          time.Duration
	retryRecovery bool
}

// Work runs a single provider claim and publishes its receipt with the successor.
func (s ProviderWorker) Work(ctx context.Context, r *queue.Run) queue.Outcome {
	progress, err := s.run(ctx, r, r.Job(), true)
	if err != nil {
		return queue.FromError(err, CauseStepFailed)
	}
	if progress.retryRecovery {
		return queue.Retry(CauseStepFailed, 0)
	}
	if progress.receipt == nil {
		return queue.Yield(CauseStepFailed, progress.hold)
	}
	outcome, err := computeDone(progress.unit, *progress.receipt)
	if err != nil {
		return queue.FromError(err, CauseStepFailed)
	}
	return outcome
}

// Exhausted reconciles an existing reservation without authorizing a new send.
func (s ProviderWorker) Exhausted(ctx context.Context, r *queue.Reconcile) queue.Resolution {
	claim := r.Job()
	progress, err := s.run(ctx, r, claim, false)
	if err != nil {
		return queue.LaterOnError(err, CauseStepFailed)
	}
	if progress.receipt == nil {
		return queue.Later(CauseStepFailed, progress.hold)
	}
	outcome, err := computeDone(progress.unit, *progress.receipt)
	if err != nil {
		return queue.LaterOnError(err, CauseStepFailed)
	}
	// PQ1 can apply DoneThen to the live reconciliation token. The current
	// queue.Resolution cannot carry a successor, so no second finish is needed.
	if err := s.Queue.SettleExternal(ctx, claim.Key, claim.Token, outcome); err != nil {
		return queue.LaterOnError(err, CauseStepFailed)
	}
	return queue.Dropped()
}

type providerGuard interface {
	Guard(ctx context.Context, fn func(context.Context, queue.Guarded) error) error
}

func (s ProviderWorker) run(ctx context.Context, guard providerGuard, claim queue.Job, maySubmit bool) (providerProgress, error) {
	job, decodeErr := DecodeJob(claim)
	if decodeErr != nil || job.Kind != KindProvider || claim.Initializing {
		return providerProgress{}, queue.Classify(ErrInvalidJob, queue.Fail(CauseInvalidJob))
	}
	key := UnitKey{OwnerID: job.OwnerID, Epoch: job.Epoch, SegmentID: job.SegmentID}
	if !matchesJobKey(key, KindProvider, claim.Key) {
		return providerProgress{}, queue.Classify(ErrInvalidJob, queue.Fail(CauseInvalidJob))
	}
	var progress providerProgress
	guardErr := guard.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		unit, authority, err := s.State.ProviderUnit(ctx, g, key)
		if err != nil {
			return err
		}
		if unit.Key != key || unit.UploadID != job.UploadID || unit.Route != rules.Provider ||
			unit.Recognizer == "" || g.Tenant() != key.OwnerID || !unitAuthority(unit, authority) {
			return queue.Classify(ErrInvalidJob, queue.Fail(CauseInvalidJob))
		}
		if checkErr := s.Fence.CheckPaid(ctx, g, authority); checkErr != nil {
			return checkErr
		}
		request := PaidRequest{Unit: unit, Operation: g.Operation(StepSpeech), Service: unit.Recognizer}
		progress, err = s.advance(ctx, g, request, authority, maySubmit)
		return err
	})
	return progress, guardErr
}

func (s ProviderWorker) advance(ctx context.Context, g queue.Guarded, request PaidRequest, authority Authority, maySubmit bool) (providerProgress, error) {
	operation, exists, err := s.State.LookupPaid(ctx, g, request)
	if err != nil {
		return providerProgress{}, fmt.Errorf("read paid reservation: %w", err)
	}
	if exists {
		return s.recoverPaid(ctx, g, request, operation)
	}
	if !maySubmit || request.Unit.Funding != rules.Platform {
		return s.hold(ctx, g, request, providerDenied, providerRetry)
	}
	grant, err := s.Policy.AuthorizeProvider(ctx, g, request)
	if err != nil {
		return providerProgress{}, fmt.Errorf("authorize provider: %w", err)
	}
	if !grant.Allowed {
		return s.hold(ctx, g, request, providerDenied, grant.RetryAfter)
	}
	return s.submitPaid(ctx, g, request, authority)
}

func (s ProviderWorker) submitPaid(ctx context.Context, g queue.Guarded, request PaidRequest, authority Authority) (providerProgress, error) {
	operation, err := s.Ledger.Reserve(ctx, g, request)
	if err != nil {
		return providerProgress{}, fmt.Errorf("reserve paid operation: %w", err)
	}
	if rules.DecidePaidAttempt(operation.Created, operation.State == PaidReserved, false, false) != rules.PaidSubmit {
		return s.recoverPaid(ctx, g, request, operation)
	}
	if checkErr := s.Fence.CheckPaid(ctx, g, authority); checkErr != nil {
		return providerProgress{}, checkErr
	}
	result, err := s.Vendor.Transcribe(ctx, g, request)
	if err != nil {
		// Once the reservation exists, every future attempt is recovery-only.
		// Move custody to the unresolved hold before allowing another claim.
		progress, holdErr := s.hold(ctx, g, request, providerUnresolved, providerRetry)
		if holdErr != nil {
			return providerProgress{}, errors.Join(holdErr, err)
		}
		progress.retryRecovery = true
		return progress, nil
	}
	return s.recordPaid(ctx, g, request, result)
}

func (s ProviderWorker) recoverPaid(ctx context.Context, g queue.Guarded, request PaidRequest, operation PaidOperation) (providerProgress, error) {
	switch operation.State {
	case PaidCommitted:
		if operation.Receipt != nil {
			if progress, err := paidReceipt(request, *operation.Receipt); err == nil {
				return progress, nil
			}
		}
		return s.hold(ctx, g, request, providerUnresolved, providerRetry)
	case PaidRefused:
		return s.hold(ctx, g, request, providerDenied, providerRetry)
	case PaidReserved:
		result, found, err := s.Vendor.Recover(ctx, g, request)
		if err != nil || !found {
			// Lack of a receipt, including an unavailable lookup, is not a
			// negative authorization to spend the reservation again.
			return s.hold(ctx, g, request, providerUnresolved, providerRetry)
		}
		return s.recordPaid(ctx, g, request, result)
	}
	return providerProgress{}, queue.ErrState
}

func (s ProviderWorker) hold(ctx context.Context, g queue.Guarded, request PaidRequest, reason string, delay time.Duration) (providerProgress, error) {
	if err := s.State.HoldProvider(ctx, g, request, reason); err != nil {
		return providerProgress{}, fmt.Errorf("retain provider custody: %w", err)
	}
	if delay <= 0 {
		delay = providerRetry
	}
	return providerProgress{hold: delay}, nil
}

func (s ProviderWorker) recordPaid(ctx context.Context, g queue.Guarded, request PaidRequest, result ResultReceipt) (providerProgress, error) {
	progress, err := paidReceipt(request, result)
	if err != nil {
		return s.hold(ctx, g, request, providerUnresolved, providerRetry)
	}
	if err := s.Ledger.Settle(ctx, g, request, PaidOperation{State: PaidCommitted, Receipt: &result}); err != nil {
		return providerProgress{}, fmt.Errorf("settle paid operation: %w", err)
	}
	return progress, nil
}

func paidReceipt(request PaidRequest, result ResultReceipt) (providerProgress, error) {
	if result.Operation != request.Operation {
		return providerProgress{}, queue.ErrState
	}
	if err := rules.ValidateComputeResult(request.Unit, &result, uriDigest(request.Unit.Audio.URI)); err != nil {
		return providerProgress{}, err
	}
	return providerProgress{unit: request.Unit, receipt: &result}, nil
}
