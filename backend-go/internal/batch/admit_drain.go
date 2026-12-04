package batch

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// CoalescingDrainStore snapshots the live drain before public forwarding and
// rechecks it when it retires the group and transfers the raw-pack custody.
type CoalescingDrainStore interface {
	CurrentCoalescingDrain(ctx context.Context, a queue.Admitting, claim CoalescingDrain) (CoalescingDrain, error)
	FinishCoalescing(ctx context.Context, a queue.Admitting, claim CoalescingDrain) error
}

// CoalescingForwardLedger binds the original handle to the admitted target.
type CoalescingForwardLedger interface {
	ForwardCoalescedAdmission(ctx context.Context, a queue.Admitting, held, target AdmissionReceipt) error
}

// FinishDrain forwards the original receipts before retiring the group. Each
// ledger update is idempotent so a failed fanout leaves a resumable sealed group.
func (s Admission) FinishDrain(ctx context.Context, claim CoalescingDrain) error {
	store, ok := s.Coalescing.(CoalescingDrainStore)
	ledger, canForward := s.IngressLedger.(CoalescingForwardLedger)
	if !ok || !canForward {
		return ErrCoalescingCustody
	}
	return s.Queue.Tenant(ctx, claim.Owner.ID, func(sc *queue.Scope) error {
		a := sc.Admitting()
		current, err := store.CurrentCoalescingDrain(ctx, a, claim)
		if err != nil {
			return err
		}
		if current.Mode == rules.CoalesceMerged {
			if err := s.forwardDrain(ctx, a, ledger, current); err != nil {
				return err
			}
		}
		return store.FinishCoalescing(ctx, a, current)
	})
}

func (s Admission) forwardDrain(ctx context.Context, a queue.Admitting, ledger CoalescingForwardLedger, claim CoalescingDrain) error {
	batches, err := claim.Batches()
	if err != nil {
		return err
	}
	target := claim.Authority
	target.UploadID, target.ContentID = batches[0].JobID, batches[0].ContentID
	preparer, ok := s.Prepare.(IngressPreparationReader)
	if !ok {
		return ErrCoalescingCustody
	}
	prepared, found, err := preparer.PreparedIngress(ctx, a, target)
	if err != nil {
		return err
	}
	if !found || prepared.Authority.UploadID != target.UploadID || prepared.Decision.Disposition != rules.CacheHit {
		return ErrCoalescingCustody
	}
	receipt := AdmissionReceipt{Authority: prepared.Authority, Digest: prepared.Decision.Digest}
	for _, member := range batches[0].Members {
		held, found, err := s.Coalescing.HeldAdmission(ctx, a, member.Authority)
		if err != nil {
			return err
		}
		if !found {
			return ErrCoalescingCustody
		}
		if err := ledger.ForwardCoalescedAdmission(ctx, a, held, receipt); err != nil {
			return err
		}
	}
	return nil
}

// RecoverCoalescingHold resumes one inert member whose Firestore bind reply was lost.
func (s Admission) RecoverCoalescingHold(ctx context.Context, authority Authority) error {
	return s.Queue.Tenant(ctx, authority.Owner.ID, func(sc *queue.Scope) error {
		return sc.Subject(ctx, admissionSubject, authority.ContentID, func() error {
			a := sc.Admitting()
			held, found, err := s.observeHold(ctx, a, authority)
			if err != nil || !found {
				return err
			}
			public, bound, err := s.IngressLedger.ObserveIngress(ctx, a, held.Authority)
			if err != nil {
				return err
			}
			_, err = s.replayHold(ctx, a, held, public, bound)
			return err
		})
	})
}
