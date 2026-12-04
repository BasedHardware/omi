package batch

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// DecodedAdmission contains the staged immutable audio and the trusted keys
// emitted by eligible original-file decoding, indexed by segment ID.
type DecodedAdmission struct {
	Upload     Upload
	SourceKeys map[string]string
}

// AdmissionLanguageProbe supplies the ordinary per-unit route and language.
type AdmissionLanguageProbe interface {
	Probe(ctx context.Context, a queue.Admitting, unit Unit) (Unit, error)
}

// SourcePreparation explicitly carries staged alias hits into the sibling transaction.
type SourcePreparation struct {
	Facts    rules.AdmissionInput
	Digest   string
	Keys     map[string]string
	Aliases  map[string]SourceAliasProposal
	Recovery queue.NewJob
}

// SourcePreparer confirms proposals before choosing ordinary unit funding.
type SourcePreparer interface {
	PrepareSourceUpload(ctx context.Context, a queue.Admitting, request SourcePreparation) (rules.AdmissionDecision, error)
}

func (s Admission) admitSourceUpload(ctx context.Context, sc *queue.Scope, decoded DecodedAdmission, probe AdmissionLanguageProbe) (rules.AdmissionDecision, error) {
	retry := rules.AdmissionDecision{Disposition: rules.Retry503}
	a := sc.Admitting()
	upload, valid := rules.NormalizeAdmission(decoded.Upload)
	if !valid {
		return rules.AdmissionDecision{Disposition: rules.Refused422}, nil
	}
	now, err := s.Clock.AdmissionNow(ctx, a)
	if err != nil {
		return retry, err
	}
	keys := decoded.SourceKeys
	if s.DisableSourceReuse {
		keys = nil
	}
	aliases, err := s.stageSourceUnits(ctx, a, upload, keys, probe, now)
	if err != nil {
		return retry, err
	}
	upload, digest, err := admissionEnvelope(upload)
	if err != nil {
		return retry, err
	}
	if len(keys) == 0 {
		return s.admitScoped(ctx, sc, upload, digest)
	}
	store, ok := s.Prepare.(SourcePreparer)
	funding, canFund := s.IngressLedger.(IngressFunding)
	if !ok || !canFund {
		return retry, ErrSourceAliasChanged
	}
	authority := uploadAuthority(upload)
	facts := rules.AdmissionInput{Upload: upload}
	if len(aliases) < len(upload.Units) {
		facts, err = funding.FundIngress(ctx, a, authority)
		if err != nil {
			return retry, err
		}
		facts.Upload = upload
		facts.AlreadyPaid = matchingPaidReceipts(upload, facts.AlreadyPaid)
		if err := observeAdmissionEntitlement(ctx, sc, facts, now); err != nil {
			return retry, err
		}
	}
	prepared, err := store.PrepareSourceUpload(ctx, a, SourcePreparation{
		Facts: facts, Digest: digest, Keys: keys, Aliases: aliases, Recovery: admissionRecoveryJob(upload),
	})
	if err != nil {
		return retry, err
	}
	if prepared.Disposition != rules.Accepted && prepared.Disposition != rules.CacheHit {
		return prepared, nil
	}
	if prepared.UploadID == "" || prepared.Digest != digest || len(prepared.Units) != len(upload.Units) {
		return retry, ErrAdmissionReceipt
	}
	// The stored units include the confirmed canonical privacy dependencies.
	upload.UploadID = prepared.UploadID
	for i, item := range prepared.Units {
		upload.Units[i] = item.Unit
	}
	return s.bind(ctx, a, uploadAuthority(upload), prepared, now, nil)
}

func (s Admission) stageSourceUnits(ctx context.Context, a queue.Admitting, upload Upload, keys map[string]string, probe AdmissionLanguageProbe, now time.Time) (map[string]SourceAliasProposal, error) {
	if len(keys) != 0 && (s.SourceLookup == nil || s.SourceObjects == nil) {
		return nil, ErrSourceAliasChanged
	}
	aliases := make(map[string]SourceAliasProposal)
	for i, unit := range upload.Units {
		key := keys[unit.Key.SegmentID]
		proposal, hit, err := StageSourceAlias(ctx, a, s.SourceLookup, s.SourceObjects, rules.SourceIdentity{Unit: unit, Key: key}, now, key != "")
		if err != nil {
			return nil, err
		}
		if hit {
			aliases[unit.Key.SegmentID] = proposal
			continue
		}
		if probe != nil {
			routed, err := probe.Probe(ctx, a, unit)
			if err != nil {
				return nil, err
			}
			unit.Language, unit.Route, unit.RouteReason = routed.Language, routed.Route, routed.RouteReason
			unit.Recognizer, unit.RequiresAdmission = routed.Recognizer, routed.RequiresAdmission
			upload.Units[i] = unit
		}
	}
	return aliases, nil
}
