package batch

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// IngressPreparation is the durable replay snapshot before or after ledger binding.
type IngressPreparation struct {
	Authority Authority
	Decision  rules.AdmissionDecision
	Sources   []Authority
}

// IngressPreparationReader reloads prepared custody before replaying a winner.
type IngressPreparationReader interface {
	PreparedIngress(ctx context.Context, a queue.Admitting, authority Authority) (IngressPreparation, bool, error)
}

// SourceAdmissionBinder checks canonical ownership and privacy inside the same
// ledger transaction that creates a binding for the prepared siblings.
type SourceAdmissionBinder interface {
	BindSourceAdmission(ctx context.Context, a queue.Admitting, receipt AdmissionReceipt, sources []Authority) (AdmissionReceipt, error)
}

func (s Admission) resumeIngress(ctx context.Context, a queue.Admitting, auth Authority, public AdmissionReceipt, bound bool) (IngressDecision, bool, error) {
	reader, ok := s.Prepare.(IngressPreparationReader)
	if !ok {
		return ingressHandle(rules.CacheHit, public.Authority.UploadID), bound, nil
	}
	prepared, found, err := reader.PreparedIngress(ctx, a, auth)
	retry := ingressHandle(rules.Retry503, "")
	if err != nil || !found {
		if bound && err == nil {
			err = ErrAdmissionReceipt
		}
		return retry, false, err
	}
	if bound && (public.Authority.UploadID != prepared.Authority.UploadID || public.Digest != prepared.Decision.Digest) {
		return retry, true, ErrAdmissionReceipt
	}
	now, err := s.Clock.AdmissionNow(ctx, a)
	if err != nil {
		return retry, true, err
	}
	decision, err := s.bindPrepared(ctx, a, admissionPoll{}, prepared.Authority, prepared.Decision, now, nil, prepared.Sources)
	if err == nil {
		decision.Disposition = rules.CacheHit
	}
	return IngressDecision{AdmissionDecision: decision}, true, err
}
