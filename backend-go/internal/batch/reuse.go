package batch

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// ErrSourceResultMissing is returned only for a definitively absent canonical result.
// backend/utils/batch_pipeline/source_reuse_intake.py:24-30.
var ErrSourceResultMissing = errors.New("batch: canonical result object missing")

// ErrSourceAliasChanged requires retrying the full intake before any sibling is
// admitted. A staged alias never changes to paid work inside the transaction.
// backend/database/batch_pipeline_source_reuse.py:134-142,232-247.
var ErrSourceAliasChanged = errors.New("batch: source alias changed before admission")

// SourceLookup loads a coherent source, unit, projection, ledger and artifact
// snapshot and verifies privacy across all source and candidate dependencies.
// The admission adapter repeats this read using the preparation transaction,
// and checks the live ledger/privacy fences on binding. A missing primary
// returns empty facts. Deletion, infrastructure failure and ambiguous reads
// return errors.
type SourceLookup interface {
	LookupSource(ctx context.Context, a queue.Admitting, source rules.SourceIdentity) (rules.SourceCanonical, error)
}

// SourceAliasMarker is the content of the encrypted local result marker, never
// a transcript copy. backend/utils/batch_pipeline/source_reuse_intake.py:42-52.
type SourceAliasMarker struct {
	Version            int
	SourceKey          string
	CanonicalSegmentID string
}

// SourceAliasObjects authenticates the canonical result and stages a marker
// against the alias's own staged audio and authority. Audio stays generation
// pinned and the marker has its own reserved artifact entry. The stage must
// remain erasable by every dependency in SourceAliasProposal.
type SourceAliasObjects interface {
	CheckCanonicalResult(ctx context.Context, a queue.Admitting, canonical Unit, result ObjectRef) error
	StageSourceAlias(ctx context.Context, a queue.Admitting, unit Unit, marker SourceAliasMarker) (ObjectRef, error)
}

// SourceAliasProposal is ephemeral during staging. When confirmed, its source
// identity, canonical link, dependencies and marker are durable admission facts.
type SourceAliasProposal struct {
	Source             rules.SourceIdentity
	Marker             SourceAliasMarker
	ResultObject       ObjectRef
	Proof              string
	CanonicalAuthority Authority
}

// StageSourceAlias checks exact-source evidence before language probing, route
// selection per unit, or allowance evaluation. The trusted decoder supplies a
// source key only for eligible, independently decoded original files. Pass its
// already staged own audio. A false match with no error continues to compute.
// backend/utils/batch_pipeline/intake.py:1140-1157,1193-1232,1287;
// backend/utils/batch_pipeline/source_reuse_intake.py:15-53.
func StageSourceAlias(ctx context.Context, a queue.Admitting, lookup SourceLookup, objects SourceAliasObjects, source rules.SourceIdentity, now time.Time, enabled bool) (SourceAliasProposal, bool, error) {
	if !enabled || source.Key == "" {
		return SourceAliasProposal{}, false, nil
	}
	if !isBatchDigest(source.Key) {
		return SourceAliasProposal{}, false, ErrSourceAliasChanged
	}
	if err := checkSourceAdmission(a, source.Unit); err != nil {
		return SourceAliasProposal{}, false, err
	}
	canonical, err := lookup.LookupSource(ctx, a, source)
	if err != nil {
		return SourceAliasProposal{}, false, fmt.Errorf("observe source canonical: %w", err)
	}
	if !rules.ExactSource(enabled, source, canonical, now, "") {
		return SourceAliasProposal{}, false, nil
	}
	err = objects.CheckCanonicalResult(ctx, a, canonical.Identity.Unit, canonical.Result.Object)
	if errors.Is(err, ErrSourceResultMissing) {
		return SourceAliasProposal{}, false, nil
	}
	if err != nil {
		return SourceAliasProposal{}, false, fmt.Errorf("authenticate canonical result: %w", err)
	}
	source.Unit.SourceConversationIDs = rules.SourceDependencies(source.Unit, canonical)
	source.Unit.RequiresAdmission = false
	if !isBatchDigest(canonical.Identity.Unit.Key.SegmentID) || !rules.ValidSourceDependencies(source.Unit.SourceConversationIDs) {
		return SourceAliasProposal{}, false, ErrSourceAliasChanged
	}
	marker := SourceAliasMarker{Version: 1, SourceKey: source.Key, CanonicalSegmentID: canonical.Identity.Unit.Key.SegmentID}
	ref, err := objects.StageSourceAlias(ctx, a, source.Unit, marker)
	if err != nil {
		return SourceAliasProposal{}, false, fmt.Errorf("stage source alias marker: %w", err)
	}
	if ref.URI == "" || ref.Generation <= 0 {
		return SourceAliasProposal{}, false, ErrSourceAliasChanged
	}
	proof, err := sourceProof(canonical)
	if err != nil {
		return SourceAliasProposal{}, false, err
	}
	return SourceAliasProposal{Source: source, Marker: marker, ResultObject: ref, Proof: proof,
		CanonicalAuthority: canonicalSourceAuthority(source.Unit, canonical)}, true, nil
}

// SourceAuthority checks the live canonical ledger and union of privacy dependencies.
type SourceAuthority interface {
	CheckSourceCanonical(ctx context.Context, a queue.Admitting, authority Authority) error
}

func canonicalSourceAuthority(unit Unit, canonical rules.SourceCanonical) Authority {
	return Authority{Owner: Owner{ID: unit.Key.OwnerID, Epoch: unit.Key.Epoch}, PrivacyGeneration: unit.PrivacyGeneration,
		ContentID: canonical.ContentID, UploadID: canonical.LedgerJobID, ConversationIDs: rules.SourceDependencies(unit, canonical)}
}

func sourceProof(canonical rules.SourceCanonical) (string, error) {
	body, err := json.Marshal(map[string]any{
		"source": canonical.Primary.SourceKey, "segment": canonical.Primary.Unit.SegmentID,
		"expires": canonical.Primary.ExpiresAt.UTC(), "content": canonical.ContentID, "job": canonical.LedgerJobID,
		"dependencies": canonical.Primary.ConversationIDs, "subjects": canonical.ConversationIDs,
		"canonical_source_subjects": canonical.Identity.Unit.SourceConversationIDs, "parts": len(canonical.Parts),
		"operation": canonical.Result.Operation, "outcome": canonical.Result.Outcome,
		"result_uri": canonical.Result.Object.URI, "result_generation": canonical.Result.Object.Generation,
		"audio_uri": canonical.Identity.Unit.Audio.URI, "audio_generation": canonical.Identity.Unit.Audio.Generation,
		"result_cleanup": canonical.ResultArtifact.CleanupAfter.UTC(), "audio_cleanup": canonical.AudioArtifact.CleanupAfter.UTC(),
	})
	if err != nil {
		return "", err
	}
	hash := sha256.Sum256(body)
	return hex.EncodeToString(hash[:]), nil
}

func checkSourceAdmission(a queue.Admitting, unit Unit) error {
	if err := a.Err(); err != nil {
		return err
	}
	if a.Tenant() != unit.Key.OwnerID || unit.Key.Epoch <= 0 || unit.Audio.URI == "" || unit.Audio.Generation <= 0 {
		return ErrSourceAliasChanged
	}
	return nil
}

// SourceAliasPrepareFacts are read under the same lock that prepares all
// siblings. OwnArtifactsReserved verifies both pins, owner, generation and
// cleanup/erasure state. ExistingAliasUnit is true for any already-owned
// segment; the caller resolves exact immutable preparation replay first.
type SourceAliasPrepareFacts struct {
	Canonical            rules.SourceCanonical
	Now                  time.Time
	ExistingAliasUnit    bool
	OwnArtifactsReserved bool
	AuthorityVerified    bool
}

// ConfirmSourceAlias converts the staged proposal inside the preparation
// transaction. The adapter checks the live privacy union and attaches the
// reservations to the new unit under those same fences.
// backend/database/batch_pipeline_source_reuse.py:134-168,232-247;
// backend/database/batch_pipeline_intake.py:260-279.
func ConfirmSourceAlias(proposal SourceAliasProposal, f SourceAliasPrepareFacts, enabled bool) (rules.AdmissionUnit, error) {
	source, marker := proposal.Source, proposal.Marker
	if f.ExistingAliasUnit || !f.OwnArtifactsReserved || !f.AuthorityVerified || marker.Version != 1 ||
		marker.SourceKey != source.Key || !isBatchDigest(source.Key) || !isBatchDigest(marker.CanonicalSegmentID) || proposal.ResultObject.URI == "" || proposal.ResultObject.Generation <= 0 ||
		!rules.ExactSource(enabled, source, f.Canonical, f.Now, marker.CanonicalSegmentID) {
		return rules.AdmissionUnit{}, ErrSourceAliasChanged
	}
	if proposal.Proof != "" {
		proof, err := sourceProof(f.Canonical)
		if err != nil || proof != proposal.Proof {
			return rules.AdmissionUnit{}, ErrSourceAliasChanged
		}
	}
	unit := source.Unit
	unit.SourceConversationIDs = rules.SourceDependencies(unit, f.Canonical)
	if !rules.ValidSourceDependencies(unit.SourceConversationIDs) {
		return rules.AdmissionUnit{}, ErrSourceAliasChanged
	}
	unit.RequiresAdmission = false
	// backend/database/batch_pipeline_source_reuse.py:161-162 and
	// backend/config/batch_pipeline.py:33. The alias marker's own outcome is success,
	// including when the canonical result was silence (WorkResult default).
	unit.FreshCapture = (float64(f.Now.Unix())+float64(f.Now.Nanosecond())/1e9)-unit.Position.CaptureAt-unit.DurationSeconds <= 600
	result := ResultReceipt{Operation: "source-alias-v1:" + unit.Key.SegmentID, Object: proposal.ResultObject, Outcome: rules.Success}
	return rules.AdmissionUnit{Unit: unit, State: rules.ResultReady, Result: &result}, nil
}

// SourceAliasActivationJob builds an alias's sole queue obligation in the
// activation transaction, including recovery. It cannot select a paid kind.
// backend/database/batch_pipeline_source_reuse.py:142-163.
func SourceAliasActivationJob(unit rules.AdmissionUnit) (queue.NewJob, error) {
	if unit.State != rules.ResultReady || unit.Result == nil || unit.Unit.RequiresAdmission ||
		unit.Result.Operation != "source-alias-v1:"+unit.Unit.Key.SegmentID {
		return queue.NewJob{}, ErrSourceAliasChanged
	}
	return NewJob(Job{
		Kind: KindCommit, OwnerID: unit.Unit.Key.OwnerID, Epoch: unit.Unit.Key.Epoch,
		SegmentID: unit.Unit.Key.SegmentID, UploadID: unit.Unit.UploadID, CommitReceipt: unit.Result,
		CustodyDeadline: unit.Unit.CustodyDeadline,
		AudioDuration:   max(time.Nanosecond, time.Duration(unit.Unit.DurationSeconds*float64(time.Second))),
	})
}
