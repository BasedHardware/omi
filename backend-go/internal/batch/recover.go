package batch

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	// AdmissionRecoveryKind is registered with the admission handler, separately
	// from the GPU kinds. A GPU pull must never claim a preparation.
	AdmissionRecoveryKind = "batch_admission_recovery"
	admissionSubject      = "batch_admit"
	admissionRetry        = 5 * time.Second
)

// ErrAdmissionUnbound means the ledger authoritatively ruled out a bind and
// fenced any in-flight bind for this preparation. A plain miss is insufficient.
var ErrAdmissionUnbound = errors.New("batch: preparation definitively unbound")

// AdmissionRecoveryDeclaration declares the local initialize/bind recovery worker.
func AdmissionRecoveryDeclaration() queue.Kind {
	return queue.Kind{
		Name: AdmissionRecoveryKind, Formats: []int{Format}, Steps: []string{StepSettled},
		Causes: []queue.Cause{CauseInvalidJob, CauseStepFailed},
	}
}

func admissionRecoveryJob(u Upload) queue.NewJob {
	return queue.NewJob{
		Key:  fmt.Sprintf("ba:%d:%s:%d:%s", len(u.OwnerID), u.OwnerID, u.Epoch, u.UploadID),
		Kind: AdmissionRecoveryKind, Tenant: u.OwnerID, Subject: u.UploadID, Format: Format,
		Step: StepSettled, Initializing: true, Meta: fmt.Appendf(nil, `{"epoch":%d}`, u.Epoch),
	}
}

// Work reconciles a prepared upload without creating a new ledger binding.
func (s Admission) Work(ctx context.Context, r *queue.Run) queue.Outcome {
	job := r.Job()
	if job.Kind != AdmissionRecoveryKind || job.Subject == "" {
		return queue.Fail(CauseInvalidJob)
	}
	if err := r.Guard(ctx, s.recovery(job)); err != nil {
		if errors.Is(err, queue.ErrLease) || errors.Is(err, context.Canceled) {
			return queue.Abort()
		}
		return queue.Yield(CauseStepFailed, admissionRetry)
	}
	return queue.Done()
}

// Exhausted reconciles the same upload after a worker dies with a live claim.
func (s Admission) Exhausted(ctx context.Context, r *queue.Reconcile) queue.Resolution {
	if err := r.Guard(ctx, s.recovery(r.Job())); err != nil {
		return queue.LaterOnError(err, CauseStepFailed)
	}
	return queue.Resolved()
}

func (s Admission) recovery(job queue.Job) func(context.Context, queue.Guarded) error {
	return func(ctx context.Context, g queue.Guarded) error {
		return s.reconcileAdmission(ctx, g, job)
	}
}

func (s Admission) reconcileAdmission(ctx context.Context, g queue.Guarded, job queue.Job) error {
	var input jobInput
	if job.Kind != AdmissionRecoveryKind || job.Subject == "" || json.Unmarshal(job.Meta, &input) != nil || input.Epoch <= 0 {
		return ErrInvalidJob
	}
	owner := Owner{ID: job.Tenant, Epoch: input.Epoch}
	preparation, err := s.Intake.Prepared(ctx, g, owner, job.Subject)
	if err != nil {
		return fmt.Errorf("read prepared upload: %w", err)
	}
	authority, err := s.preparedAuthority(ctx, g, owner, job.Subject, preparation)
	if err != nil {
		return err
	}
	receipt, found, err := s.Ledger.FindAdmission(ctx, g, authority)
	if errors.Is(err, ErrAdmissionUnbound) {
		return s.Intake.CancelPreparation(ctx, g, authority.Owner, job.Subject)
	}
	if err != nil {
		return fmt.Errorf("read batch admission proof: %w", err)
	}
	if !found || !matchingAdmission(receipt, authority, preparation.Digest) {
		return ErrAdmissionReceipt
	}
	jobs, err := activationJobs(preparation)
	if err != nil {
		return err
	}
	return s.Intake.RecoverAdmission(ctx, g, receipt, jobs)
}

// PreparedAdmissionFacts reads the content and subject scope of the preparation.
type PreparedAdmissionFacts interface {
	PreparedAuthority(ctx context.Context, g queue.Guarded, owner Owner, uploadID string) (Authority, error)
}

func (s Admission) preparedAuthority(ctx context.Context, g queue.Guarded, owner Owner, uploadID string, decision rules.AdmissionDecision) (Authority, error) {
	if len(decision.Units) == 0 || decision.UploadID != uploadID {
		return Authority{}, ErrAdmissionReceipt
	}
	authority, err := s.Facts.PreparedAuthority(ctx, g, owner, uploadID)
	if err != nil {
		return Authority{}, fmt.Errorf("read prepared authority: %w", err)
	}
	if authority.Owner != owner || authority.UploadID != uploadID || authority.ContentID == "" ||
		authority.PrivacyGeneration != decision.Units[0].Unit.PrivacyGeneration {
		return Authority{}, ErrAdmissionReceipt
	}
	return authority, nil
}
