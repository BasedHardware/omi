package rules

import (
	"slices"
	"strings"
	"time"
	"unicode/utf8"
)

// SourceReuseEnabled parses BATCH_SOURCE_REUSE_ENABLED. A nil value is unset;
// an explicitly empty value is off. backend/config/batch_pipeline_source_reuse.py:6-7.
func SourceReuseEnabled(raw *string) bool {
	if raw == nil {
		return true
	}
	switch strings.ToLower(strings.TrimSpace(*raw)) {
	case "true", "1", "on", "yes":
		return true
	default:
		return false
	}
}

// SourceDecodeFacts are the trusted edge's capture and decoder observations.
type SourceDecodeFacts struct {
	FileCount                                              int
	Device                                                 string
	RecordOrigin, ExplicitTarget, Sampled, Coalesced       bool
	AlternateDecoder, CoverageClaims, Session, ClockPolicy bool
	AllFilenamesProveClock                                 bool
}

// EligibleForSourceDecode selects exact-file packing. The edge must check every
// filename for early/future clocks, clock-run metadata and parse errors, then
// retain the Python decoder's ordering, deduplication and per-file key derivation.
// backend/utils/batch_pipeline/intake.py:1109-1127,1784-1791;
// backend/utils/sync/source_reuse_decode.py:43-63,75-107.
func EligibleForSourceDecode(enabled bool, f SourceDecodeFacts) bool {
	return enabled && f.Device != "" && f.FileCount >= 1 && f.FileCount <= 64 &&
		!f.RecordOrigin && !f.ExplicitTarget && !f.Sampled && !f.Coalesced &&
		!f.AlternateDecoder && !f.CoverageClaims && !f.Session && !f.ClockPolicy &&
		f.AllFilenamesProveClock
}

// SourceIdentity binds the edge-derived key to immutable owner and capture facts.
type SourceIdentity struct {
	Unit Unit
	Key  string
}

// SourcePrimary is the source's exclusive projection receipt.
type SourcePrimary struct {
	Unit              UnitKey
	SourceKey         string
	PrivacyGeneration int64
	Complete          bool
	ExpiresAt         time.Time
	ConversationIDs   []string
}

// SourceProjection describes the persisted summary or a part of a result.
type SourceProjection struct {
	Ready         bool
	Disposition   string
	PrivacyReason string
}

// SourceArtifact describes a reservation in the canonical artifact inventory.
type SourceArtifact struct {
	Ref                            ObjectRef
	OwnerID                        string
	PrivacyGeneration              int64
	CleanupAfter                   time.Time
	ErasureRequested, WritePending bool
}

// SourceCanonical holds the facts about an original unit, its ledger and its
// result/artifact records read for the same source key.
type SourceCanonical struct {
	Primary                       SourcePrimary
	Identity                      SourceIdentity
	Alias, ProjectionErased       bool
	State                         UnitState
	Result                        ResultReceipt
	ResultMatchesLog              bool
	Projection                    SourceProjection
	Parts                         []SourceProjection
	BindingOwnerID, BindingJobID  string
	LedgerJobID, LedgerStatus     string
	ContentID                     string
	ConversationIDs               []string
	AudioArtifact, ResultArtifact SourceArtifact
}

// ExactSource checks whether the receipt licenses an intake alias. Matching a
// settled ledger and remaining artifact custody is mandatory even when Python's
// separate racer switch allows an already-paid projection racer to use an
// unsettled ledger (backend/config/batch_pipeline_source_reuse.py:10-14).
// backend/database/batch_pipeline_source_reuse.py:55-125,128-141.
func ExactSource(enabled bool, s SourceIdentity, c SourceCanonical, now time.Time, expectedSegment string) bool {
	item, primary, original := s.Unit, c.Primary, c.Identity.Unit
	if !enabled || s.Key == "" || primary.SourceKey != s.Key || c.Identity.Key != s.Key ||
		primary.Unit != original.Key || original.Key.SegmentID == "" || original.Key.SegmentID == item.Key.SegmentID ||
		(expectedSegment != "" && original.Key.SegmentID != expectedSegment) ||
		primary.PrivacyGeneration != item.PrivacyGeneration || !sameSourceOwner(item, original) ||
		!c.Primary.Complete || !c.Primary.ExpiresAt.After(now) ||
		c.Alias || c.BindingOwnerID != item.Key.OwnerID || c.State != Committed ||
		original.DurationSeconds != item.DurationSeconds || original.Position.CaptureAt != item.Position.CaptureAt {
		return false
	}
	return sourceProjectionReady(c) &&
		liveSourceArtifact(c.AudioArtifact, original.Audio, item, now) &&
		liveSourceArtifact(c.ResultArtifact, c.Result.Object, item, now)
}

func sameSourceOwner(item, original Unit) bool {
	return original.Key.OwnerID == item.Key.OwnerID && original.Key.Epoch == item.Key.Epoch &&
		original.PrivacyGeneration == item.PrivacyGeneration
}

func sourceProjectionReady(c SourceCanonical) bool {
	return c.ResultMatchesLog && !c.ProjectionErased && plainSourceProjection(c.Projection) &&
		!slices.ContainsFunc(c.Parts, func(p SourceProjection) bool { return !plainSourceProjection(p) }) &&
		c.LedgerStatus == "completed" && c.BindingJobID != "" && c.LedgerJobID == c.BindingJobID &&
		(c.Result.Outcome == Success || c.Result.Outcome == Silence)
}

func plainSourceProjection(p SourceProjection) bool {
	return p.Ready && p.Disposition == "" && p.PrivacyReason == ""
}

func liveSourceArtifact(a SourceArtifact, ref ObjectRef, item Unit, now time.Time) bool {
	return ref.URI != "" && ref.Generation > 0 && a.Ref == ref &&
		a.OwnerID == item.Key.OwnerID && a.PrivacyGeneration == item.PrivacyGeneration &&
		(a.CleanupAfter.IsZero() || a.CleanupAfter.After(now)) && !a.ErasureRequested && !a.WritePending
}

// SourceDependencies returns every source and output subject that must still
// pass the live privacy check. Canonical binding/output IDs come from the store.
// backend/database/batch_pipeline_source_reuse.py:37-52,123-125,204-221.
func SourceDependencies(item Unit, c SourceCanonical) []string {
	ids := slices.Concat(c.Primary.ConversationIDs, c.ConversationIDs, item.SourceConversationIDs, c.Identity.Unit.SourceConversationIDs)
	ids = append(ids, item.TargetConversationID, item.CaptureSourceID, c.Identity.Unit.TargetConversationID, c.Identity.Unit.CaptureSourceID)
	slices.Sort(ids)
	return slices.Compact(slices.DeleteFunc(ids, func(id string) bool { return id == "" }))
}

// ValidSourceDependencies is the bound on a WorkItem's same-owner subjects.
// backend/utils/batch_pipeline/contracts.py:138-141.
func ValidSourceDependencies(ids []string) bool {
	return len(ids) <= 256 && !slices.ContainsFunc(ids, func(id string) bool {
		return id == "" || strings.Contains(id, "/") || utf8.RuneCountInString(id) > 128
	})
}
