package batch

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// AdmissionPreparer supplies two facts missing from Intake.Prepare: the full
// immutable upload and the recovery job. It inserts both in the same transaction.
type AdmissionPreparer interface {
	PrepareUpload(ctx context.Context, a queue.Admitting, upload Upload, decision rules.AdmissionDecision, recovery queue.NewJob) (rules.AdmissionDecision, error)
}

// Admission coordinates inert preparation, ledger binding and sibling activation.
type Admission struct {
	Queue              *queue.Store
	Prepare            AdmissionPreparer
	Intake             Intake
	Facts              PreparedAdmissionFacts
	Ledger             AdmissionLedger
	Clock              Clock
	IngressLedger      IngressLedger
	Coalescing         CoalescingIngress
	CoalescingPolicy   CoalescingPolicy
	SourceLookup       SourceLookup
	SourceObjects      SourceAliasObjects
	DisableSourceReuse bool
}

// Admit processes the immutable envelope under the tenant and content fences.
func (s Admission) Admit(ctx context.Context, request Upload) (rules.AdmissionDecision, error) {
	upload, digest, err := admissionEnvelope(request)
	if err != nil {
		if errors.Is(err, errAdmissionEnvelope) {
			err = nil
		}
		return rules.AdmissionDecision{Disposition: rules.Refused422}, err
	}
	decision := rules.AdmissionDecision{Disposition: rules.Retry503}
	err = s.Queue.Tenant(ctx, upload.OwnerID, func(sc *queue.Scope) error {
		return sc.Subject(ctx, admissionSubject, upload.ContentID, func() error {
			var admitErr error
			decision, admitErr = s.admitDecoded(ctx, sc, upload, digest)
			return admitErr
		})
	})
	return decision, err
}

func (s Admission) admitDecoded(ctx context.Context, sc *queue.Scope, upload Upload, digest string) (rules.AdmissionDecision, error) {
	a := sc.Admitting()
	held, found, err := s.observeHold(ctx, a, uploadAuthority(upload))
	if err != nil {
		return rules.AdmissionDecision{Disposition: rules.Retry503}, err
	}
	if !found {
		return s.admitScoped(ctx, sc, upload, digest)
	}
	if s.IngressLedger == nil {
		return rules.AdmissionDecision{Disposition: rules.Retry503}, ErrAdmissionReceipt
	}
	public, bound, err := s.IngressLedger.ObserveIngress(ctx, a, held.Authority)
	if err != nil {
		return rules.AdmissionDecision{Disposition: rules.Retry503}, err
	}
	result, err := s.replayHold(ctx, a, held, public, bound)
	return result.AdmissionDecision, err
}

var errAdmissionEnvelope = errors.New("batch: invalid admission envelope")

func admissionEnvelope(request Upload) (Upload, string, error) {
	upload, valid := rules.NormalizeAdmission(request)
	if !valid {
		return Upload{}, "", errAdmissionEnvelope
	}
	canonical, err := rules.CanonicalAdmission(upload)
	if err != nil {
		return Upload{}, "", err
	}
	hash := sha256.Sum256(canonical)
	return upload, hex.EncodeToString(hash[:]), nil
}

func (s Admission) admitScoped(ctx context.Context, sc *queue.Scope, upload Upload, digest string) (rules.AdmissionDecision, error) {
	return s.admitScopedWith(ctx, sc, upload, digest, nil, nil)
}

func (s Admission) admitScopedWith(ctx context.Context, sc *queue.Scope, upload Upload, digest string, drain *CoalescingDrain, conversion *AdmissionReceipt) (rules.AdmissionDecision, error) {
	retry := rules.AdmissionDecision{Disposition: rules.Retry503}
	a := sc.Admitting()
	authority := uploadAuthority(upload)
	facts, err := s.Ledger.ObserveAdmission(ctx, a, authority)
	if err == nil && conversion != nil && facts.Existing != nil && facts.Existing.Digest == conversion.Digest {
		if funding, ok := s.IngressLedger.(IngressFunding); ok {
			facts, err = funding.FundIngress(ctx, a, authority)
		} else {
			err = ErrCoalescingCustody
		}
	}
	if err != nil {
		return retry, fmt.Errorf("observe batch admission: %w", err)
	}
	facts.Upload = upload
	facts.AlreadyPaid = matchingPaidReceipts(upload, facts.AlreadyPaid)
	decision := rules.DecideAdmission(facts, digest)
	if decision.Disposition != rules.Accepted && decision.Disposition != rules.CacheHit {
		return decision, nil
	}
	if drain == nil && decision.Disposition == rules.CacheHit {
		if _, ok := s.Prepare.(IngressPreparationReader); ok {
			public := AdmissionReceipt{Authority: authority, Digest: decision.Digest}
			public.Authority.UploadID = decision.UploadID
			ingress, _, resumeErr := s.resumeIngress(ctx, a, authority, public, true)
			return ingress.AdmissionDecision, resumeErr
		}
	}
	now, err := s.Clock.AdmissionNow(ctx, a)
	if err != nil {
		return retry, fmt.Errorf("read admission time: %w", err)
	}
	if entitlementErr := observeAdmissionEntitlement(ctx, sc, facts, now); entitlementErr != nil {
		return retry, entitlementErr
	}
	prepared, err := s.prepareAdmission(ctx, a, upload, decision, drain)
	if err != nil {
		return retry, fmt.Errorf("prepare batch upload: %w", err)
	}
	if prepared.Disposition != rules.Accepted && prepared.Disposition != rules.CacheHit {
		return prepared, nil
	}
	if prepared.UploadID == "" || prepared.Digest != digest || len(prepared.Units) != len(upload.Units) {
		return retry, ErrAdmissionReceipt
	}
	return s.bind(ctx, a, pollFields(upload), authority, prepared, now, conversion)
}

// Positive generations gate provider and GPU jobs even after a lost bind.
func observeAdmissionEntitlement(ctx context.Context, sc *queue.Scope, facts rules.AdmissionInput, now time.Time) error {
	if facts.EntitlementGeneration <= 0 {
		return nil
	}
	err := sc.ObserveEntitlement(ctx, queue.EntitlementSnapshot{
		ChangedAt: now, Exhausted: facts.Exhausted, Generation: facts.EntitlementGeneration,
	})
	if err != nil {
		return fmt.Errorf("observe batch entitlement: %w", err)
	}
	return nil
}

// admissionPoll carries the phone-poll fields INT1 stores on the receipt.
type admissionPoll struct {
	Lane       rules.Lane
	TotalFiles int
}

func pollFields(upload Upload) admissionPoll {
	return admissionPoll{Lane: upload.Lane, TotalFiles: upload.TotalFiles}
}

func (s Admission) bind(ctx context.Context, a queue.Admitting, poll admissionPoll, authority Authority, preparation rules.AdmissionDecision, now time.Time, conversion *AdmissionReceipt) (rules.AdmissionDecision, error) {
	return s.bindPrepared(ctx, a, poll, authority, preparation, now, conversion, nil)
}

func (s Admission) bindPrepared(ctx context.Context, a queue.Admitting, poll admissionPoll, authority Authority, preparation rules.AdmissionDecision, now time.Time, conversion *AdmissionReceipt, sources []Authority) (rules.AdmissionDecision, error) {
	retry := rules.AdmissionDecision{Disposition: rules.Retry503, UploadID: preparation.UploadID}
	authority.UploadID = preparation.UploadID
	next := AdmissionReceipt{Authority: authority, Digest: preparation.Digest, Accepted: now,
		Lane: poll.Lane, TotalFiles: poll.TotalFiles, TotalSegments: len(preparation.Units)}
	var receipt AdmissionReceipt
	var err error
	switch {
	case conversion != nil:
		receipt, err = s.IngressLedger.ConvertAdmission(ctx, a, *conversion, next)
	case len(sources) != 0:
		ledger, ok := s.Ledger.(SourceAdmissionBinder)
		if !ok {
			return retry, ErrSourceAliasChanged
		}
		receipt, err = ledger.BindSourceAdmission(ctx, a, next, sources)
	default:
		receipt, err = s.Ledger.BindAdmission(ctx, a, next)
	}
	if err != nil {
		return retry, fmt.Errorf("bind batch upload: %w", err)
	}
	if !matchingAdmission(receipt, authority, preparation.Digest) {
		return retry, ErrAdmissionReceipt
	}
	jobs, err := activationJobs(preparation)
	if err != nil {
		return retry, err
	}
	if err := s.Intake.Activate(ctx, a, receipt, jobs); err != nil {
		return retry, fmt.Errorf("activate batch upload: %w", err)
	}
	return preparation, nil
}

// ErrAdmissionReceipt is returned if the ledger's proof differs from preparation.
var ErrAdmissionReceipt = errors.New("batch: admission receipt mismatch")

func matchingAdmission(receipt AdmissionReceipt, expected Authority, digest string) bool {
	actual := receipt.Authority
	return digest != "" && receipt.Digest == digest && actual.Owner == expected.Owner &&
		actual.UploadID == expected.UploadID && actual.ContentID == expected.ContentID &&
		actual.PrivacyGeneration == expected.PrivacyGeneration && !receipt.Accepted.IsZero() &&
		slices.Equal(actual.ConversationIDs, expected.ConversationIDs)
}

func uploadAuthority(upload Upload) Authority {
	ids := []string{upload.ConversationID}
	for _, unit := range upload.Units {
		ids = append(ids, unit.TargetConversationID, unit.CaptureSourceID)
		ids = append(ids, unit.SourceConversationIDs...)
	}
	return Authority{
		Owner: Owner{ID: upload.OwnerID, Epoch: upload.Epoch}, PrivacyGeneration: upload.PrivacyGeneration,
		UploadID: upload.UploadID, ContentID: upload.ContentID, ConversationIDs: subjectIDs(ids),
	}
}

func subjectIDs(ids []string) []string {
	slices.Sort(ids)
	return slices.Compact(slices.DeleteFunc(ids, func(id string) bool { return id == "" }))
}

func activationJobs(preparation rules.AdmissionDecision) ([]queue.NewJob, error) {
	jobs := make([]queue.NewJob, 0, len(preparation.Units))
	for _, item := range preparation.Units {
		unit := item.Unit
		if item.State == rules.ResultReady && item.Result == nil {
			return nil, ErrAdmissionReceipt
		}
		if item.State != rules.ResultReady && item.State != rules.Pending {
			continue
		}
		if item.State == rules.ResultReady && item.Result.Operation == "source-alias-v1:"+unit.Key.SegmentID {
			job, err := SourceAliasActivationJob(item)
			if err != nil {
				return nil, err
			}
			jobs = append(jobs, job)
			continue
		}
		kind := computeKind(unit)
		if item.State == rules.ResultReady {
			kind = KindCommit
		}
		job, err := NewJob(Job{
			Kind: kind, OwnerID: unit.Key.OwnerID, Epoch: unit.Key.Epoch, SegmentID: unit.Key.SegmentID,
			UploadID: preparation.UploadID, CustodyDeadline: unit.CustodyDeadline,
			AudioDuration: max(time.Nanosecond, time.Duration(unit.DurationSeconds*float64(time.Second))), CommitReceipt: item.Result,
		})
		if err != nil {
			return nil, err
		}
		jobs = append(jobs, job)
	}
	return jobs, nil
}

func computeKind(unit Unit) Kind {
	if unit.Route == rules.Provider {
		return KindProvider
	}
	switch unit.Priority {
	case rules.Fresh:
		return KindComputeFresh
	case rules.Recent:
		return KindComputeRecent
	case rules.Deep:
		return KindComputeDeep
	}
	return ""
}

func matchingPaidReceipts(upload Upload, receipts map[string]ResultReceipt) map[string]ResultReceipt {
	if len(receipts) == 0 {
		return nil
	}
	matched := make(map[string]ResultReceipt, len(receipts))
	for _, unit := range upload.Units {
		receipt, found := receipts[unit.Key.SegmentID]
		if !found {
			continue
		}
		job, err := NewJob(Job{Kind: KindProvider, OwnerID: unit.Key.OwnerID, Epoch: unit.Key.Epoch, SegmentID: unit.Key.SegmentID})
		if err == nil && receipt.Operation == queue.OperationID(job.Key, StepSpeech) &&
			rules.ValidateComputeResult(unit, &receipt, uriDigest(unit.Audio.URI)) == nil {
			matched[unit.Key.SegmentID] = receipt
		}
	}
	return matched
}
