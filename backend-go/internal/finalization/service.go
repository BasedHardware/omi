package finalization

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Service admits durable intents and runs ordinary finalization. The binary
// supplies the ports. Admitting and running can be deployed separately.
type Service struct {
	InterruptedHandback InterruptedNotesHandback
	ConfirmNotesReceipt CommittedNotesLookup

	Queue        *queue.Store
	Outbox       Outbox
	Folded       FoldedAdmission
	Handback     FoldedHandback
	Documents    Documents
	Lifecycle    Lifecycle
	Replay       ReplayStore
	Quiet        QuietStore
	Summaries    SummaryStore
	Meeting      MeetingEvidence
	Batch        BatchCustody
	Gateway      Gateway
	NotesPrompt  NotesPrompt
	Effects      Effects
	Targets      IntegrationTargets
	Integrations Integrations
}

// Admit commits the outbox before dispatch. If dispatch fails the returned
// intent remains durable and may be dispatched by the outbox reconciler.
func (s *Service) Admit(ctx context.Context, req AdmissionRequest) (Intent, error) {
	if _, ok := rules.ProcessingMode(req.Trigger); !ok || req.Ref.Owner == "" || req.Ref.ID == "" {
		return Intent{}, ErrInvalid
	}
	if (req.RequiresDispatch || req.Trigger == rules.SilentBackfill) && !req.DispatchAvailable {
		return Intent{}, ErrDispatchUnavailable
	}
	if req.Trigger == rules.SyncUpdate {
		if req.RequiresBYOK || !req.DispatchAvailable || s.Folded == nil {
			return Intent{}, ErrDispatchUnavailable
		}
		return s.admitFoldedSync(ctx, req)
	}
	if req.Trigger == rules.SilentBackfill && (req.BackfillRunID == "" || req.ExpectedUpdateTime.IsZero() || req.RequiresBYOK) {
		return Intent{}, ErrInvalid
	}
	var intent Intent
	err := s.Queue.Tenant(ctx, req.Ref.Owner, func(scope *queue.Scope) error {
		var err error
		intent, err = s.Outbox.Admit(ctx, scope.Admitting(), req, func(facts rules.AdmissionFacts) rules.AdmissionAction {
			return rules.Admission(req.Trigger, req.RecoveryCutoff, req.RequireExpiredLease, facts)
		})
		if err != nil || intent == (Intent{}) {
			return err
		}
		if intent.Ref != req.Ref {
			return ErrInvalid
		}
		_, err = enqueueIntent(ctx, scope, intent)
		return err
	})
	return intent, err
}

// Dispatch enqueues an already accepted intent. It is safe to repeat after
// either a failed enqueue or a lost dispatch response.
func (s *Service) Dispatch(ctx context.Context, in Intent) (queue.Job, error) {
	if in.FoldedSync() {
		return queue.Job{}, ErrInvalid
	}
	return s.enqueue(ctx, in)
}

// StageFoldedSync persists the SQL half of admission without binding the
// conversation. Only a queue with the folded generation declared can stage
// it. Its worker must acquire the matching durable conversation binding
// before running effects.
func (s *Service) StageFoldedSync(ctx context.Context, in Intent) (queue.Job, error) {
	if !in.FoldedSync() {
		return queue.Job{}, ErrInvalid
	}
	job, err := s.enqueue(ctx, in)
	if err == nil && job.Outcome != nil {
		return queue.Job{}, queue.ErrState
	}
	return job, err
}

func (s *Service) enqueue(ctx context.Context, in Intent) (queue.Job, error) {
	var job queue.Job
	err := s.Queue.Tenant(ctx, in.Ref.Owner, func(scope *queue.Scope) error {
		var err error
		job, err = enqueueIntent(ctx, scope, in)
		return err
	})
	return job, err
}

func enqueueIntent(ctx context.Context, scope *queue.Scope, in Intent) (queue.Job, error) {
	newJob, err := in.newJob()
	if err != nil {
		return queue.Job{}, err
	}
	job, _, err := scope.Enqueue(ctx, newJob)
	if err != nil {
		return queue.Job{}, err
	}
	if !matchesEnqueuedIntent(job, in) {
		return queue.Job{}, ErrInvalid
	}
	return job, nil
}

func matchesEnqueuedIntent(job queue.Job, in Intent) bool {
	existing, err := readIntent(job)
	return err == nil && job.Kind == Kind && existing == in
}

type ordinarySyncWorkKey struct{}

// OrdinarySyncWork reports whether the context belongs to a serving ordinary-sync attempt.
func OrdinarySyncWork(ctx context.Context) bool {
	return ctx.Value(ordinarySyncWorkKey{}) != nil
}

func (s *Service) withWorkload(ctx context.Context, in Intent) context.Context {
	if s.NotesPrompt != nil && in.Trigger == rules.SyncUpdate && !in.RequiresBYOK {
		return context.WithValue(ctx, ordinarySyncWorkKey{}, true)
	}
	return ctx
}

// Work loads the bound row, persists structure, and commits fanout before
// acknowledging queue success.
func (s *Service) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	in, err := readIntent(run.Job())
	if err != nil {
		return queue.Fail(CauseInvalid)
	}
	ctx = s.withWorkload(ctx, in)
	claim := Claim{Intent: in, Epoch: run.Job().Token, BudgetRequeues: run.Job().BudgetRequeues,
		LiveBYOK: run.Secret() != "", Initializing: run.Job().Initializing}
	state, snapshot, err := s.beginWork(ctx, run, claim)
	if err != nil {
		return s.workError(ctx, run, claim, err)
	}
	if outcome := completionOutcome(state); outcome != nil {
		return outcome
	}
	pending, err := s.recoverNotes(ctx, run, claim)
	if err != nil {
		return s.workError(ctx, run, claim, err)
	}
	if snapshot.JobID == "" {
		snapshot, err = s.load(ctx, run, claim)
		if err != nil {
			return s.workError(ctx, run, claim, err)
		}
	}
	finished, err := s.prepareBatch(ctx, run, claim, snapshot)
	if err != nil {
		return s.workError(ctx, run, claim, err)
	}
	if finished {
		return queue.Done()
	}
	var claimed Fanout
	if processErr := s.process(ctx, run, claim, snapshot, pending, &claimed); processErr != nil {
		return s.workError(ctx, run, claim, processErr)
	}
	state, fanoutErr := s.fanout(ctx, run, claim, claimed)
	if fanoutErr != nil {
		return s.workError(ctx, run, claim, fanoutErr)
	}
	if outcome := completionOutcome(state); outcome != nil {
		return outcome
	}
	state, err = s.completion(ctx, run, claim)
	if err != nil {
		return s.workError(ctx, run, claim, err)
	}
	if outcome := completionOutcome(state); outcome != nil {
		return outcome
	}
	return queue.Retry(CauseStore, 0)
}

func completionOutcome(state TerminalState) queue.Outcome {
	switch state {
	case TerminalComplete:
		return queue.Done()
	case TerminalDeliveryDropped:
		return queue.DoneWith(CauseDeliveryDropped)
	case TerminalStale, TerminalDeadLetter:
		return queue.Fence(CauseStale)
	case TerminalPending:
		return nil
	}
	return queue.Fail(CauseInvalid)
}

type guardedRun interface {
	Job() queue.Job
	Guard(context.Context, func(context.Context, queue.Guarded) error) error
}

type syncBeginDocuments interface {
	BeginSync(context.Context, queue.Guarded, Claim) (Conversation, bool, error)
}

func (s *Service) beginWork(ctx context.Context, run guardedRun, claim Claim) (TerminalState, Conversation, error) {
	source, available := s.Documents.(syncBeginDocuments)
	if !available || !s.usesServingNotes(claim) {
		state, err := s.begin(ctx, run, claim)
		return state, Conversation{}, err
	}
	var snapshot Conversation
	var reconcile bool
	err := s.guardBegin(ctx, run, claim, func(ctx context.Context, g queue.Guarded) error {
		var err error
		snapshot, reconcile, err = source.BeginSync(ctx, g, claim)
		return err
	})
	if err != nil {
		return TerminalPending, Conversation{}, err
	}
	if reconcile {
		state, err := s.completion(ctx, run, claim)
		return state, Conversation{}, err
	}
	return TerminalPending, snapshot, validateSource(claim, snapshot)
}

// guardBegin settles prior receipts before either begin path can fence a
// stale or discarded revision. Initializing claims do not own it yet.
func (s *Service) guardBegin(ctx context.Context, run guardedRun, claim Claim, begin func(context.Context, queue.Guarded) error) error {
	job := run.Job()
	replay := claim.Reconcile || job.Attempts > 1 || job.BudgetRequeues > 0 || job.Reason != nil
	return run.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		if replay && !claim.Initializing {
			event := IntegrationEvent{ConversationID: claim.Intent.Ref.ID, Revision: claim.Intent.Revision}
			if _, err := s.Integrations.Deliver(ctx, g, event, nil, DeliveryBudget{}); err != nil {
				return err
			}
		}
		return begin(ctx, g)
	})
}

func (s *Service) begin(ctx context.Context, run guardedRun, claim Claim) (TerminalState, error) {
	var reconcile bool
	err := s.guardBegin(ctx, run, claim, func(ctx context.Context, g queue.Guarded) error {
		var err error
		reconcile, err = s.Lifecycle.Begin(ctx, g, claim)
		return err
	})
	if err != nil {
		return TerminalPending, err
	}
	if reconcile || claim.Reconcile {
		return s.completion(ctx, run, claim)
	}
	return TerminalPending, nil
}

func (s *Service) completion(ctx context.Context, run guardedRun, claim Claim) (TerminalState, error) {
	var state TerminalState
	err := run.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		var err error
		state, err = s.Lifecycle.ReconcileCompletion(ctx, g, claim)
		return err
	})
	return state, err
}

func (s *Service) workError(ctx context.Context, run *queue.Run, claim Claim, err error) queue.Outcome {
	if errors.Is(err, ErrFoldedUnbound) && run.Job().Initializing {
		return queue.Retry(CauseStore, 0)
	}
	if !errors.Is(err, ErrStale) {
		return queue.FromError(err, CauseStore)
	}
	state, fenceErr := s.fence(ctx, run, claim)
	if fenceErr != nil {
		return queue.FromError(fenceErr, CauseStore)
	}
	if outcome := completionOutcome(state); outcome != nil {
		return outcome
	}
	return queue.Retry(CauseStore, 0)
}

func (s *Service) fence(ctx context.Context, run guardedRun, claim Claim) (TerminalState, error) {
	var state TerminalState
	err := run.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		var fenceErr error
		state, fenceErr = s.Lifecycle.Fence(ctx, g, claim)
		return fenceErr
	})
	return state, err
}

// Exhausted reconciles a fanout commit before resolving failure. The queue owns
// the delay and accounting for the single automatic budget grant.
func (s *Service) Exhausted(ctx context.Context, run *queue.Reconcile) queue.Resolution {
	in, err := readIntent(run.Job())
	if err != nil {
		return queue.Park()
	}
	ctx = s.withWorkload(ctx, in)
	if in.FoldedSync() && run.Job().Initializing && s.Folded != nil {
		expired, expireErr := s.expireFoldedSync(ctx, run, in)
		if errors.Is(expireErr, queue.ErrLease) || errors.Is(expireErr, context.Canceled) {
			return queue.Dropped()
		}
		if expireErr != nil {
			return queue.RecoverInitialization(false)
		}
		if expired {
			return queue.Fenced(CauseStale)
		}
		return queue.RecoverInitialization(true)
	}
	claim := Claim{Intent: in, Epoch: run.Job().Token, BudgetRequeues: run.Job().BudgetRequeues,
		LiveBYOK: run.Secret() != "", Reconcile: true, Initializing: run.Job().Initializing}
	state, err := s.begin(ctx, run, claim)
	if errors.Is(err, ErrFoldedUnbound) && run.Job().Initializing {
		return queue.Fenced(CauseStale)
	}
	if errors.Is(err, ErrStale) {
		state, err = s.completion(ctx, run, claim)
	}
	if err == nil && state == TerminalPending && !run.WillBudgetRequeue() {
		err = run.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
			var closeErr error
			state, closeErr = s.Lifecycle.DeadLetter(ctx, g, claim, run.Cause(), run.Transient())
			return closeErr
		})
	}
	if errors.Is(err, ErrStale) {
		state, err = s.fence(ctx, run, claim)
	}
	if err != nil {
		return queue.LaterOnError(err, CauseStore)
	}
	switch state {
	case TerminalComplete:
		return queue.Resolved()
	case TerminalDeliveryDropped:
		return queue.ResolvedWith(CauseDeliveryDropped)
	case TerminalStale:
		return queue.Fenced(CauseStale)
	case TerminalDeadLetter:
		return queue.Park()
	case TerminalPending:
		if run.WillBudgetRequeue() {
			return queue.Park()
		}
	}
	return queue.Later(CauseStore, 0)
}
