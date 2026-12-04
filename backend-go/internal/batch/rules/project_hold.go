package rules

import (
	"math"
	"time"
)

// AssignmentConflict is the bounded subtype reported by the assignment planner.
type AssignmentConflict string

// Assignment conflict subtypes.
const (
	ConflictOther                   AssignmentConflict = "other"
	ConflictProvenanceMismatch      AssignmentConflict = "provenance_mismatch"
	ConflictRedirectCycle           AssignmentConflict = "redirect_cycle"
	ConflictRedirectChainTooLong    AssignmentConflict = "redirect_chain_too_long"
	ConflictDonorTombstone          AssignmentConflict = "donor_tombstone_no_redirect"
	ConflictAncestryFlatten         AssignmentConflict = "ancestry_flatten_rejected"
	ConflictSizeCapRollover         AssignmentConflict = "size_cap_rollover_unavailable"
	ConflictCorrectedSpeech         AssignmentConflict = "corrected_speech_changed"
	ConflictBridgeSource            AssignmentConflict = "bridge_source_not_tombstone"
	ConflictContainedDonor          AssignmentConflict = "contained_donor_not_contained"
	ConflictLiveTarget              AssignmentConflict = "live_target_not_persisted"
	ConflictLineageAmbiguous        AssignmentConflict = "lineage_ownership_ambiguous"
	ConflictRecordTargetMissing     AssignmentConflict = "record_target_missing"
	ConflictRecordTargetRetired     AssignmentConflict = "record_target_retired"
	ConflictRecordTargetDiscarded   AssignmentConflict = "record_target_discarded"
	ConflictRecordFinalizePending   AssignmentConflict = "record_finalize_pending"
	ConflictRecordRouteOwnerChanged AssignmentConflict = "record_route_owner_changed"
	ConflictRecordPrivacyChanged    AssignmentConflict = "record_privacy_changed"
	ConflictV3Custody               AssignmentConflict = "v3_custody"
)

// ConflictEvidence carries capture-end evidence and the frozen hold policy.
// Nil capture is unknown; nil freshness does not establish a backfill lane.
type ConflictEvidence struct {
	Subtype         AssignmentConflict
	HoldRecovery    bool
	FreshCapture    *bool
	LateUpload      bool
	CaptureAt       *float64
	DurationSeconds float64
}

// QuarantineAssignmentConflict ports projection_hold_policy.py:22-53 and
// sync/assignment_errors.py:32-78. The enabled policy requires both old
// capture-end evidence and a late row to hold ordinary writer conflicts.
func QuarantineAssignmentConflict(in ConflictEvidence, now time.Time) bool {
	late := in.LateUpload || in.FreshCapture != nil && !*in.FreshCapture
	if in.HoldRecovery {
		if in.Subtype == ConflictLineageAmbiguous || in.Subtype == ConflictRecordTargetDiscarded {
			return true
		}
		late = late && in.CaptureAt != nil && finiteNonnegative(*in.CaptureAt) &&
			finiteNonnegative(in.DurationSeconds) && in.DurationSeconds > 0 &&
			float64(now.Unix())+float64(now.Nanosecond())/1e9-(*in.CaptureAt+in.DurationSeconds) >= 6*3600
	}
	switch in.Subtype {
	case ConflictProvenanceMismatch, ConflictRedirectCycle, ConflictRedirectChainTooLong,
		ConflictDonorTombstone, ConflictAncestryFlatten, ConflictSizeCapRollover,
		ConflictCorrectedSpeech, ConflictContainedDonor, ConflictRecordTargetRetired,
		ConflictRecordRouteOwnerChanged, ConflictRecordPrivacyChanged, ConflictV3Custody:
		return true
	case ConflictLiveTarget, ConflictLineageAmbiguous, ConflictRecordTargetMissing,
		ConflictRecordFinalizePending, ConflictRecordTargetDiscarded:
		return late
	case ConflictBridgeSource, ConflictOther:
		return false
	}
	return false
}

func finiteNonnegative(value float64) bool {
	return value >= 0 && !math.IsInf(value, 0)
}
