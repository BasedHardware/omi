package batch

import (
	"cmp"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// CoalescingPolicy comes from the upload producer environment (Python
// backend/config/batch_pipeline_coalescing.py:22-35).
type CoalescingPolicy struct {
	Enabled                   bool
	FreeWindow, BacklogWindow string
}

// CoalescingMember is an original upload's independently pollable receipt.
// Raw pins the encrypted pack of original .bin files and frozen arguments
// (backend/utils/batch_pipeline/upload_coalescing.py:195-229). FrozenPolicy
// contains the edge-resolved BatchUnitPolicy.to_dict snapshot (that file's
// lines 226,336-340), separate from the original decoder arguments.
type CoalescingMember struct {
	Authority
	Raw          ObjectRef
	SourceID     string
	Target       string
	Packing      rules.CoalescePacking
	Lane         rules.Lane
	Priority     rules.Priority
	Language     string
	PolicyID     string
	FrozenPolicy json.RawMessage
	Entitlement  string
}

// CoalescingOffer contains only trusted preparatory metadata. CompatibilityKey
// is server-derived using the exact Python tuple and canonical JSON digest
// (backend/database/batch_pipeline_coalescing_identity.py:8-34), including
// original filename stream tuples and geolocation.
type CoalescingOffer struct {
	Member           CoalescingMember
	Eligibility      rules.CoalesceEligibility
	CompatibilityKey string
	// OfferedAt is the authoritative clock sampled before packing or staging
	// the raw files, as in upload_coalescing.py:166,182-188,224,240.
	OfferedAt time.Time
}

// CoalescingOfferRequest is the immutable input to the atomic custody decision.
type CoalescingOfferRequest struct {
	Member           CoalescingMember
	CompatibilityKey string
	NewGroupID       string
	Window           time.Duration
	OfferedAt        time.Time
}

// CoalescingOfferRule applies with the content owner, head and quota locked.
type CoalescingOfferRule func(rules.CoalesceOfferFacts) rules.CoalesceDecision

// CoalescingAdmissionStore executes the rule with current custody and live
// privacy. The offer clock is fixed before any raw file I/O. Create/join atomically bind the original content
// and status handle, its raw-pack artifact and group membership in Postgres.
// Hold the runnable wake behind the fenced public ledger binding and recover
// incomplete bindings from the prepared hold before new work may overtake it.
// Release advances the old group's wake; wait/bypass never own this upload.
// Return an error on ambiguous ownership, including a failed ledger bridge.
//
// The extended-reader fact is true only for a current complete roster and
// matching reader advertisements (backend/database/batch_coalescing_capabilities.py:48-68).
type CoalescingAdmissionStore interface {
	OfferCoalescing(ctx context.Context, a queue.Admitting, offer CoalescingOfferRequest, decide CoalescingOfferRule) (rules.CoalesceDecision, error)
}

// ErrCoalescingCustody means the offered hold or sealed drain lacks a valid fence.
var ErrCoalescingCustody = errors.New("batch: invalid coalescing custody")

// OfferCoalescing is called after existing-content, route and privacy selection,
// before ordinary decode (backend/utils/batch_pipeline/intake.py:1055-1112).
// Only Bypass can continue there. Create/Join return the original 202 handle;
// Existing replays the winner. Wait/Release return the retryable 503 with
// Retry-After: 1 (backend/utils/batch_pipeline/upload_coalescing.py:240-263).
func OfferCoalescing(ctx context.Context, a queue.Admitting, store CoalescingAdmissionStore, offer CoalescingOffer, policy CoalescingPolicy) (rules.CoalesceDecision, error) {
	member := offer.Member
	member.Target = offer.Eligibility.Target
	if !rules.EligibleForCoalescing(policy.Enabled, offer.Eligibility) || !member.Packing.Valid() {
		return rules.CoalesceDecision{Action: rules.CoalesceBypass}, nil
	}
	if err := a.Err(); err != nil {
		return rules.CoalesceDecision{}, err
	}
	if a.Tenant() != member.Owner.ID || member.Owner.Epoch <= 0 || member.UploadID == "" || member.Raw.URI == "" ||
		member.Raw.Generation <= 0 || !isBatchDigest(offer.CompatibilityKey) || !isBatchDigest(member.ContentID) ||
		!isBatchDigest(member.PolicyID) || !json.Valid(member.FrozenPolicy) || offer.OfferedAt.IsZero() {
		return rules.CoalesceDecision{}, ErrCoalescingCustody
	}
	groupID, err := coalescingDigest(offer.CompatibilityKey, member.ContentID)
	if err != nil {
		return rules.CoalesceDecision{}, err
	}
	sourceID, err := CoalescingSourceID(member.ContentID)
	if err != nil {
		return rules.CoalesceDecision{}, err
	}
	if member.SourceID != sourceID {
		return rules.CoalesceDecision{}, ErrCoalescingCustody
	}
	window := rules.CoalescingWindow(member.Entitlement, member.Lane, member.Priority, policy.FreeWindow, policy.BacklogWindow)
	result, err := store.OfferCoalescing(ctx, a, CoalescingOfferRequest{
		Member: member, CompatibilityKey: offer.CompatibilityKey, NewGroupID: groupID, Window: window, OfferedAt: offer.OfferedAt,
	}, func(f rules.CoalesceOfferFacts) rules.CoalesceDecision {
		f.Now = offer.OfferedAt
		return rules.DecideCoalescing(f, member.Packing, member.Entitlement, window)
	})
	if err != nil {
		return rules.CoalesceDecision{}, fmt.Errorf("offer coalesced custody: %w", err)
	}
	switch result.Action {
	case rules.CoalesceCreate, rules.CoalesceJoin:
		result.JobID = member.UploadID
	case rules.CoalesceExisting, rules.CoalesceBypass, rules.CoalesceWait, rules.CoalesceRelease:
	default:
		return rules.CoalesceDecision{}, ErrCoalescingCustody
	}
	return result, nil
}

// CoalescingSourceID derives the raw pack's staging identity before offer.
// backend/utils/batch_pipeline/upload_coalescing.py:195-203.
func CoalescingSourceID(contentID string) (string, error) {
	if !isBatchDigest(contentID) {
		return "", ErrCoalescingCustody
	}
	return coalescingDigest("held-source", contentID)
}

func coalescingDigest(first, second string) (string, error) {
	body, err := json.Marshal([2]string{first, second})
	if err != nil {
		return "", fmt.Errorf("encode coalescing identity: %w", err)
	}
	hash := sha256.Sum256(body)
	return hex.EncodeToString(hash[:]), nil
}

func isBatchDigest(value string) bool {
	decoded, err := hex.DecodeString(value)
	return err == nil && len(decoded) == sha256.Size && hex.EncodeToString(decoded) == value
}

// CoalescingDrain is a sealed snapshot obtained through the custody store.
type CoalescingDrain struct {
	Authority
	GroupID    string
	Token      string
	State      rules.CoalesceState
	Mode       rules.CoalesceMode
	LeaseUntil time.Time
	Members    []CoalescingMember
}

// Allows checks the live group against the claim inside the admit transaction.
// The adapter also checks current privacy. backend/database/batch_pipeline_coalescing.py:166-176.
func (claim CoalescingDrain) Allows(current CoalescingDrain, now time.Time) bool {
	return claim.GroupID != "" && claim.GroupID == current.GroupID && claim.Owner == current.Owner &&
		claim.PrivacyGeneration == current.PrivacyGeneration && claim.Token != "" &&
		claim.Token == current.Token && current.State == rules.CoalesceSealed &&
		current.LeaseUntil.After(now) && claim.Mode == current.Mode &&
		(claim.Mode == rules.CoalesceMerged || claim.Mode == rules.CoalesceIndividual)
}

// CoalescingBatch is one invocation of the canonical decoder on original files
// and one admission. Member order also determines the frozen first arguments.
type CoalescingBatch struct {
	ContentID string
	JobID     string
	Members   []CoalescingMember
}

// Batches returns a single merged decode of the ordered original files, or one
// original admission per member when the hold was sealed in individual mode.
// The edge restores the original files, concatenates path lists (not bytes),
// unions raw_capture_paths, and reenters with the sealed claim, frozen policy
// and declared language. The decoder may still produce multiple units.
// backend/database/batch_pipeline_coalescing.py:149-159;
// backend/utils/batch_pipeline/upload_coalescing.py:293-346;
// backend/utils/batch_pipeline/intake.py:1568-1588.
func (claim CoalescingDrain) Batches() ([]CoalescingBatch, error) {
	if claim.State != rules.CoalesceSealed || !isBatchDigest(claim.GroupID) || len(claim.Members) == 0 {
		return nil, ErrCoalescingCustody
	}
	members := slices.Clone(claim.Members)
	slices.SortFunc(members, func(a, b CoalescingMember) int {
		if order := cmp.Compare(a.Packing.Start, b.Packing.Start); order != 0 {
			return order
		}
		return cmp.Compare(a.ContentID, b.ContentID)
	})
	switch claim.Mode {
	case rules.CoalesceMerged:
		content, err := coalescingDigest(claim.GroupID, "merged")
		if err != nil {
			return nil, err
		}
		return []CoalescingBatch{{ContentID: content, JobID: "bp_" + content, Members: members}}, nil
	case rules.CoalesceIndividual:
		batches := make([]CoalescingBatch, 0, len(members))
		for _, m := range members {
			batches = append(batches, CoalescingBatch{ContentID: m.ContentID, JobID: m.UploadID, Members: []CoalescingMember{m}})
		}
		return batches, nil
	}
	return nil, ErrCoalescingCustody
}

// ConvertsOriginal permits replacing only the matching unforwarded held intake,
// after Allows and live privacy are checked in the same transaction.
// backend/utils/batch_pipeline/intake.py:1554-1565;
// backend/database/batch_pipeline_intake.py:152-168.
func (claim CoalescingDrain) ConvertsOriginal(heldGroupID, heldTarget, existingJobID, proposedJobID string) bool {
	return claim.Mode == rules.CoalesceIndividual && claim.GroupID != "" && heldGroupID == claim.GroupID &&
		heldTarget == "" && existingJobID != "" && existingJobID == proposedJobID
}
