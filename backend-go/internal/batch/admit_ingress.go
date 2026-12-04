package batch

import (
	"context"
	"fmt"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// AdmissionIngress carries trusted edge facts. Decode is lazy so a hold, retry,
// or existing winner neither decodes nor probes audio.
type AdmissionIngress struct {
	Authority
	Eligibility rules.CoalesceEligibility
	Drain       *CoalescingDrain
	Producer    AdmissionProducer
}

// AdmissionProducer stages the trusted edge's original pack or decoded envelope.
type AdmissionProducer interface {
	Pack(ctx context.Context, a queue.Admitting, offeredAt time.Time) (CoalescingOffer, error)
	Decode(ctx context.Context, a queue.Admitting) (DecodedAdmission, error)
}

// IngressDecision includes the transport retry hint for an unaccepted offer.
type IngressDecision struct {
	rules.AdmissionDecision
	RetryAfter time.Duration
}

// IngressLedger resolves ownership and fences privacy without reading funding.
// A hold conversion compares the exact original receipt in the ledger transaction.
type IngressLedger interface {
	ObserveIngress(ctx context.Context, a queue.Admitting, authority Authority) (AdmissionReceipt, bool, error)
	ConvertAdmission(ctx context.Context, a queue.Admitting, held, next AdmissionReceipt) (AdmissionReceipt, error)
}

// CoalescingIngress owns the prepared hold and records the public ledger proof.
type CoalescingIngress interface {
	CoalescingAdmissionStore
	HeldAdmission(ctx context.Context, a queue.Admitting, authority Authority) (AdmissionReceipt, bool, error)
	BindHeldAdmission(ctx context.Context, a queue.Admitting, receipt AdmissionReceipt) error
}

// AdmitIngress resolves ownership under both fences before packing or decoding.
func (s Admission) AdmitIngress(ctx context.Context, in AdmissionIngress) (IngressDecision, error) {
	result := ingressHandle(rules.Retry503, "")
	if !eraseID(in.Owner.ID) || !eraseID(in.ContentID) || !eraseID(in.UploadID) || in.Owner.Epoch <= 0 ||
		in.PrivacyGeneration < 0 || !rules.ValidSourceDependencies(in.ConversationIDs) {
		result.Disposition = rules.Refused422
		return result, nil
	}
	if s.IngressLedger == nil {
		return result, ErrAdmissionReceipt
	}
	err := s.Queue.Tenant(ctx, in.Owner.ID, func(sc *queue.Scope) error {
		return sc.Subject(ctx, admissionSubject, in.ContentID, func() error {
			var err error
			result, err = s.admitIngressScoped(ctx, sc, in)
			return err
		})
	})
	return result, err
}

func (s Admission) admitIngressScoped(ctx context.Context, sc *queue.Scope, in AdmissionIngress) (IngressDecision, error) {
	a := sc.Admitting()
	retry := ingressHandle(rules.Retry503, "")
	public, found, err := s.IngressLedger.ObserveIngress(ctx, a, in.Authority)
	if err != nil {
		return retry, err
	}
	held, heldFound, err := s.observeHold(ctx, a, in.Authority)
	if err != nil {
		return retry, err
	}
	if in.Drain == nil {
		if heldFound {
			return s.replayHold(ctx, a, held, public, found)
		}
		result, resumed, resumeErr := s.resumeIngress(ctx, a, in.Authority, public, found)
		if resumed || resumeErr != nil {
			return result, resumeErr
		}
		result, offered, offerErr := s.offerIngress(ctx, a, in)
		if offered || offerErr != nil {
			return result, offerErr
		}
	}
	var conversion *AdmissionReceipt
	if in.Drain != nil && in.Drain.Mode == rules.CoalesceIndividual && heldFound {
		conversion = &held
	}
	return s.decodeIngress(ctx, sc, in, conversion)
}

func (s Admission) decodeIngress(ctx context.Context, sc *queue.Scope, in AdmissionIngress, conversion *AdmissionReceipt) (IngressDecision, error) {
	retry := ingressHandle(rules.Retry503, "")
	a := sc.Admitting()
	if in.Producer == nil {
		return retry, ErrAdmissionReceipt
	}
	decodedUpload, err := in.Producer.Decode(ctx, a)
	if err != nil {
		return retry, err
	}
	upload := decodedUpload.Upload
	decoded := uploadAuthority(upload)
	if decoded.Owner != in.Owner || decoded.ContentID != in.ContentID || decoded.UploadID != in.UploadID ||
		decoded.PrivacyGeneration != in.PrivacyGeneration {
		return retry, ErrAdmissionReceipt
	}
	if in.Drain == nil {
		var probe AdmissionLanguageProbe
		if configured, ok := in.Producer.(AdmissionLanguageProbe); ok {
			probe = configured
		}
		decision, admitErr := s.admitSourceUpload(ctx, sc, decodedUpload, probe)
		return IngressDecision{AdmissionDecision: decision}, admitErr
	}
	upload, digest, err := admissionEnvelope(upload)
	if err != nil {
		return ingressHandle(rules.Refused422, ""), err
	}
	decision, err := s.admitScopedWith(ctx, sc, upload, digest, in.Drain, conversion)
	return IngressDecision{AdmissionDecision: decision}, err
}

func (s Admission) observeHold(ctx context.Context, a queue.Admitting, authority Authority) (AdmissionReceipt, bool, error) {
	if s.Coalescing == nil {
		return AdmissionReceipt{}, false, nil
	}
	return s.Coalescing.HeldAdmission(ctx, a, authority)
}

func ingressHandle(disposition rules.AdmissionDisposition, handle string) IngressDecision {
	decision := rules.AdmissionDecision{Disposition: disposition, UploadID: handle}
	return IngressDecision{AdmissionDecision: decision}
}

func (s Admission) replayHold(ctx context.Context, a queue.Admitting, held, public AdmissionReceipt, found bool) (IngressDecision, error) {
	retry := ingressHandle(rules.Retry503, held.Authority.UploadID)
	if found && public.Authority.UploadID != held.Authority.UploadID {
		return retry, ErrCoalescingCustody
	}
	if found && public.Digest != held.Digest {
		// An individual drain replaced the held receipt in place.
		return ingressHandle(rules.CacheHit, public.Authority.UploadID), nil
	}
	bound, err := s.Ledger.BindAdmission(ctx, a, held)
	if err != nil {
		return retry, err
	}
	if !matchingAdmission(bound, held.Authority, held.Digest) {
		return retry, ErrCoalescingCustody
	}
	if err := s.Coalescing.BindHeldAdmission(ctx, a, bound); err != nil {
		return retry, err
	}
	return ingressHandle(rules.CacheHit, held.Authority.UploadID), nil
}

func (s Admission) offerIngress(ctx context.Context, a queue.Admitting, in AdmissionIngress) (IngressDecision, bool, error) {
	retry := ingressHandle(rules.Retry503, "")
	if !rules.EligibleForCoalescing(s.CoalescingPolicy.Enabled, in.Eligibility) {
		return retry, false, nil
	}
	if s.Coalescing == nil || in.Producer == nil {
		return retry, true, ErrCoalescingCustody
	}
	now, err := s.Clock.AdmissionNow(ctx, a)
	if err != nil {
		return retry, true, err
	}
	offer, err := in.Producer.Pack(ctx, a, now)
	if err != nil {
		return retry, true, err
	}
	if !slices.Contains(in.ConversationIDs, in.Eligibility.Target) {
		return retry, true, ErrCoalescingCustody
	}
	offer.Member.Authority = in.Authority
	offer.OfferedAt, offer.Eligibility = now, in.Eligibility
	decision, err := OfferCoalescing(ctx, a, s.Coalescing, offer, s.CoalescingPolicy)
	if err != nil {
		return retry, true, err
	}
	switch decision.Action {
	case rules.CoalesceBypass:
		return retry, false, nil
	case rules.CoalesceWait, rules.CoalesceRelease:
		retry.RetryAfter = time.Second
		return retry, true, nil
	case rules.CoalesceCreate, rules.CoalesceJoin, rules.CoalesceExisting:
		resolved, err := s.resolveCoalescingOffer(ctx, a, in.Authority, decision.Action)
		return resolved, true, err
	}
	return retry, true, fmt.Errorf("unexpected coalescing action: %w", ErrCoalescingCustody)
}

func (s Admission) resolveCoalescingOffer(ctx context.Context, a queue.Admitting, auth Authority, action rules.CoalesceAction) (IngressDecision, error) {
	retry := ingressHandle(rules.Retry503, "")
	held, found, err := s.observeHold(ctx, a, auth)
	if err != nil {
		return retry, err
	}
	if found {
		result, err := s.replayHold(ctx, a, held, AdmissionReceipt{}, false)
		if err == nil && action != rules.CoalesceExisting {
			result.Disposition = rules.Accepted
		}
		return result, err
	}
	if action == rules.CoalesceExisting {
		result, resumed, err := s.resumeIngress(ctx, a, auth, AdmissionReceipt{}, false)
		if resumed || err != nil {
			return result, err
		}
	}
	return retry, ErrCoalescingCustody
}

// DrainPreparer applies the live group and held-receipt fences in the preparation transaction.
type DrainPreparer interface {
	PrepareDrain(ctx context.Context, a queue.Admitting, upload Upload, decision rules.AdmissionDecision, recovery queue.NewJob, drain CoalescingDrain) (rules.AdmissionDecision, error)
}

// IngressFunding supplies fresh funding facts when an exact held receipt is
// being converted instead of replayed.
type IngressFunding interface {
	FundIngress(ctx context.Context, a queue.Admitting, authority Authority) (rules.AdmissionInput, error)
}

func (s Admission) prepareAdmission(ctx context.Context, a queue.Admitting, upload Upload, decision rules.AdmissionDecision, drain *CoalescingDrain) (rules.AdmissionDecision, error) {
	recovery := admissionRecoveryJob(upload)
	if drain == nil {
		return s.Prepare.PrepareUpload(ctx, a, upload, decision, recovery)
	}
	store, ok := s.Prepare.(DrainPreparer)
	if !ok {
		return rules.AdmissionDecision{}, ErrCoalescingCustody
	}
	return store.PrepareDrain(ctx, a, upload, decision, recovery, *drain)
}
