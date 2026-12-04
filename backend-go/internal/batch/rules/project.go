package rules

import (
	"math"
	"slices"
	"time"
)

// Projection rule coverage (B18–B22):
//
//   - Predecessor order, multipart continuation and holds: TestProjectPartsKeepsOrderAndHold.
//   - Empty recovery, supersession, deletion, payload and poison dispositions: TestProjectionDisposition.
//   - Capture age, structural ambiguity and hold policy: TestProjectionConflictHoldPolicy.
//   - Whole upload, partial custody and strict silence: TestSettleSiblings, TestSettlePartialReplayKeepsChargeChain,
//     TestSettleCompletedReplayRepairsDeletedOutputs
//     and TestSettleSiblingsZeroSpeechShortcut.
//   - Usage reservation and fair-use once-keys: TestSettleUsageIdempotence.
//   - Phone poll, deletion and held/allowance hints: TestPhonePollCustodyShapes,
//     TestPhonePollPrecedenceAndFields and TestPhonePollAllowanceAndOperatorWait.
//
// B21 claim identity and lease expiry are checked by the guarded shell. These
// rules decide from its current transactional facts and issue no side effects.

// ProjectionAction is the next pure assignment or failure disposition.
type ProjectionAction string

// Assignment and retry actions.
const (
	ProjectAssign         ProjectionAction = "assign"
	ProjectEmpty          ProjectionAction = "empty"
	ProjectRecoveredEmpty ProjectionAction = "no_recoverable_speech"
	ProjectRecordEmpty    ProjectionAction = "record_empty"
	ProjectSuperseded     ProjectionAction = "superseded"
	ProjectDeleted        ProjectionAction = "deleted"
	ProjectReplay         ProjectionAction = "replay"
	ProjectHold           ProjectionAction = "hold"
	ProjectWaitWriter     ProjectionAction = "wait_writer"
	ProjectRetry          ProjectionAction = "retry"
	ProjectBlocked        ProjectionAction = "blocked"
	ProjectPrivacyFence   ProjectionAction = "privacy_fence"
)

// ProjectionFailure is the adapter's classification at the point where an error occurred.
// Wrapped aborted commits belong to FailureInfrastructure, including exhausted contention
// reported as ValueError (projection.py:179-221).
type ProjectionFailure string

// Failure categories passed by projection adapters.
const (
	FailureNone                ProjectionFailure = ""
	FailureReplay              ProjectionFailure = "replay"
	FailureSuperseded          ProjectionFailure = "superseded"
	FailureConversationDeleted ProjectionFailure = "conversation_deleted"
	FailureAmbiguousGeneration ProjectionFailure = "ambiguous_generation"
	FailureConflict            ProjectionFailure = "conflict"
	FailureInvalidPayload      ProjectionFailure = "payload_contract"
	FailureInfrastructure      ProjectionFailure = "infrastructure"
	FailureBlocked             ProjectionFailure = "blocked"
	FailurePrivacyFence        ProjectionFailure = "privacy_fence"
	FailureUnexpected          ProjectionFailure = "unexpected"
)

// ProjectionHoldReason records why recovery owns a unit whose ordering can settle.
type ProjectionHoldReason string

// Durable projection hold reasons.
const (
	HoldAmbiguousGeneration ProjectionHoldReason = "ambiguous_generation"
	HoldConflict            ProjectionHoldReason = "conflict"
	HoldPayloadContract     ProjectionHoldReason = "payload_contract"
	HoldPoisonHead          ProjectionHoldReason = "poison_head"
)

// TerminalEmptyEvidence describes the authenticated recovery payload and original unit.
type TerminalEmptyEvidence struct {
	Version         int
	PayloadOutcome  Outcome
	AudioSeconds    float64
	DurationSeconds float64
}

// ProjectDispositionInput contains the verified assignment observations. HeadFailure
// selects the walk-level backstop for a failure escaping the assignment seams.
type ProjectDispositionInput struct {
	Outcome         Outcome
	TerminalEmpty   TerminalEmptyEvidence
	RecordOrigin    bool
	NativeRecord    bool
	SilenceReadSkip bool
	PrivacyDeleted  bool
	Failure         ProjectionFailure
	Conflict        ConflictEvidence
	HeadFailure     bool
	FirstBlockedAt  time.Time
	Now             time.Time
}

// ProjectDispositionDecision describes the receipt to persist, or why the cursor waits.
// FirstBlockedAt is populated only when starting a bounded retry episode.
type ProjectDispositionDecision struct {
	Action         ProjectionAction
	HoldReason     ProjectionHoldReason
	FirstBlockedAt time.Time
	EmptyReady     bool
}

// ProjectionDisposition chooses assignment or an empty receipt, then classifies failures.
// ProjectionBlocked and non-deletion privacy denials have their own paths.
// See projection.py:646-716,1051-1087,1299-1343.
func ProjectionDisposition(in ProjectDispositionInput) ProjectDispositionDecision {
	if in.PrivacyDeleted {
		return ProjectDispositionDecision{Action: ProjectDeleted}
	}
	switch in.Failure {
	case FailureNone:
		action := assignmentAction(in.Outcome, in.TerminalEmpty)
		if in.RecordOrigin && (action == ProjectEmpty || action == ProjectRecoveredEmpty) {
			action = ProjectRecordEmpty
		}
		return ProjectDispositionDecision{
			Action: action, EmptyReady: action == ProjectEmpty && in.SilenceReadSkip && !in.NativeRecord,
		}
	case FailureReplay:
		return ProjectDispositionDecision{Action: ProjectReplay}
	case FailureSuperseded:
		return ProjectDispositionDecision{Action: ProjectSuperseded}
	case FailureConversationDeleted:
		return ProjectDispositionDecision{Action: ProjectDeleted}
	case FailureBlocked:
		return ProjectDispositionDecision{Action: ProjectBlocked}
	case FailurePrivacyFence:
		return ProjectDispositionDecision{Action: ProjectPrivacyFence}
	case FailureAmbiguousGeneration:
		return ProjectDispositionDecision{Action: ProjectHold, HoldReason: HoldAmbiguousGeneration}
	case FailureInvalidPayload:
		if !in.HeadFailure {
			return ProjectDispositionDecision{Action: ProjectHold, HoldReason: HoldPayloadContract}
		}
	case FailureConflict:
		if !QuarantineAssignmentConflict(in.Conflict, in.Now) {
			return retryProjectionHead(in, ProjectWaitWriter)
		}
		if !in.HeadFailure {
			return ProjectDispositionDecision{Action: ProjectHold, HoldReason: HoldConflict}
		}
	case FailureInfrastructure:
		return retryProjectionHead(in, ProjectRetry)
	case FailureUnexpected:
	}
	return ProjectDispositionDecision{Action: ProjectHold, HoldReason: HoldPoisonHead}
}

// Silence needs no recovered-byte proof. Terminal empty requires version 1 and
// matching outcome/duration within 100 ms (projection.py:676-695).
func assignmentAction(outcome Outcome, evidence TerminalEmptyEvidence) ProjectionAction {
	switch outcome {
	case Success:
		return ProjectAssign
	case Silence:
		return ProjectEmpty
	case NoRecoverableSpeech:
		if evidence.Version == 1 && evidence.PayloadOutcome == NoRecoverableSpeech &&
			math.Abs(evidence.AudioSeconds-evidence.DurationSeconds) <= 0.1 {
			return ProjectRecoveredEmpty
		}
	}
	return ProjectBlocked
}

// The first blocked timestamp survives retries. Exactly 24 hours may still
// retry (projection.py:248-250,1051-1087).
func retryProjectionHead(in ProjectDispositionInput, action ProjectionAction) ProjectDispositionDecision {
	const bound = 24 * time.Hour
	if !in.FirstBlockedAt.IsZero() && in.Now.Sub(in.FirstBlockedAt) > bound {
		return ProjectDispositionDecision{Action: ProjectHold, HoldReason: HoldPoisonHead}
	}
	if in.FirstBlockedAt.IsZero() {
		return ProjectDispositionDecision{Action: action, FirstBlockedAt: in.Now}
	}
	return ProjectDispositionDecision{Action: action}
}

// ProjectParts decides ordered assignment progress from the bound part plan and
// durable receipts. Auth, predecessor identity and the current lease must also
// be checked by the fenced write. A held state is never promoted by good parts.
// See batch_pipeline_projection_session.py:416-477,647-715 and
// batch_pipeline_projection_outbox.py:72-74,147-161.
func ProjectParts(in ProjectionInput) ProjectionDecision {
	out := ProjectionDecision{State: in.State, HoldReason: in.HoldReason}
	if in.Entry.Sequence <= 0 || in.Entry.Sequence-1 != in.Head.ProjectedSequence {
		return out
	}
	if in.State == ProjectionFenced || in.State == ProjectionProjected {
		out.Advance = true
		return out
	}
	for _, id := range in.PlannedPartIDs {
		if !slices.ContainsFunc(in.AppliedParts, func(part ProjectionPart) bool { return part.ID == id }) {
			out.ApplyPartIDs = []string{id}
			return out
		}
	}
	if len(in.PlannedPartIDs) != 0 || in.State == ProjectionHeld {
		out.Advance = true
		if out.State != ProjectionHeld {
			out.State = ProjectionProjected
		}
	}
	return out
}
