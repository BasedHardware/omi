package rules

import "time"

// PhoneStatus is the public job state.
type PhoneStatus string

// Phone-facing status values.
const (
	PhoneQueued     PhoneStatus = "queued"
	PhoneProcessing PhoneStatus = "processing"
	PhoneCompleted  PhoneStatus = "completed"
	PhoneFailed     PhoneStatus = "failed"
)

// LedgerStatus distinguishes a full or partial result from an in-progress ledger.
type LedgerStatus string

// Settled ledger states.
const (
	LedgerCompleted LedgerStatus = "completed"
	LedgerPartial   LedgerStatus = "partial"
)

// StatusReason is a public poll or content result reason.
type StatusReason string

// Reason codes for custody and completion.
const (
	ReasonOwnerCancelled      StatusReason = "owner_cancelled"
	ReasonConversationDeleted StatusReason = "conversation_deleted"
	ReasonSourceDeleted       StatusReason = "source_deleted"
	ReasonArtifactMissing     StatusReason = "batch_artifact_missing"
	ReasonUnitHeld            StatusReason = "batch_unit_held"
	ReasonAllowanceHeld       StatusReason = "allowance_held"
)

// PollAccess says whether the response can expose public fields.
type PollAccess string

// Status access outcomes.
const (
	PollAllowed        PollAccess = "allowed"
	PollNotFound       PollAccess = "not_found"
	PollForbidden      PollAccess = "forbidden"
	PollPrivacyBlocked PollAccess = "privacy_blocked"
)

// PollPrivacy is the authority result from checking the source and result IDs.
type PollPrivacy string

// Observed privacy dispositions.
const (
	PollPrivacyClear       PollPrivacy = "clear"
	PollOnlyUserDeletions  PollPrivacy = "only_user_deletions"
	PollOtherPrivacyDenial PollPrivacy = "blocked"
)

// PollSibling is the status-relevant observation of a unit after any redrive.
type PollSibling struct {
	State           UnitState
	Recovery        RecoveryState
	RetainedReason  RetainedReason
	Leased          bool
	OperatorOpen    bool
	AllowanceHeld   bool
	ArtifactMissing bool
	InputExpiring   bool
	AudioErased     bool
}

// PhonePollInput holds authenticated ledger facts. FrameOutcomes are supplied by
// the capture-evidence rule; nil means the field is absent.
type PhonePollInput struct {
	JobID                string
	Lane                 Lane
	TotalFiles           int
	Found                bool
	OwnerMatches         bool
	GenerationMatches    bool
	Privacy              PollPrivacy
	Cancelled            bool
	Ledger               LedgerStatus
	Result               *ContentResult
	CompletedAt          *time.Time
	Siblings             []PollSibling
	HeldTerminalEnabled  bool
	FrameOutcomesEnabled bool
	FrameOutcomes        []FrameOutcome
	Now                  time.Time
}

// PhonePoll is the typed public response. An empty Reason or nil RetryAfter
// should be omitted; IncludeCompletedAt distinguishes null from an absent field.
type PhonePoll struct {
	Access             PollAccess
	JobID              string
	Status             PhoneStatus
	Lane               Lane
	TotalFiles         int
	TotalSegments      int
	ProcessedSegments  int
	SuccessfulSegments int
	FailedSegments     int
	Errors             []string
	Result             *ContentResult
	Reason             StatusReason
	CompletedAt        *time.Time
	IncludeCompletedAt bool
	PollAfterMS        int
	RetryAfter         *int64
}

const (
	pollSoon          = 3000
	pollHeld          = 300000
	workerQuarantined = "batch_worker_quarantined"
)

type pollCounts struct {
	committed, failed, terminalHolds, expiring, missing int
	recovering, active, operatorOpen, erased            bool
	onAllowance                                         int
}

// DerivePhonePoll mirrors intake.py:246-267,294-499. The Go-pinned read
// path supplies the facts materialized at transitions; it does not redrive.
func DerivePhonePoll(in PhonePollInput) PhonePoll {
	if !in.Found {
		return PhonePoll{Access: PollNotFound}
	}
	if !in.OwnerMatches {
		return PhonePoll{Access: PollForbidden}
	}
	out := PhonePoll{
		Access: PollAllowed, JobID: in.JobID, Lane: in.Lane, TotalFiles: in.TotalFiles,
		TotalSegments: len(in.Siblings), Errors: []string{},
	}
	if in.Cancelled {
		return cancelledPoll(out)
	}
	counts := countPollSiblings(in.Siblings)
	completed := in.Ledger == LedgerCompleted && validCompleted(in.Result)
	if counts.erased || !in.GenerationMatches {
		return PhonePoll{Access: PollPrivacyBlocked}
	}
	switch in.Privacy {
	case PollOnlyUserDeletions:
		if completed && counts.missing == 0 {
			return deletedPoll(in, out)
		}
		return PhonePoll{Access: PollPrivacyBlocked}
	case PollPrivacyClear:
	case PollOtherPrivacyDenial:
		return PhonePoll{Access: PollPrivacyBlocked}
	default:
		return PhonePoll{Access: PollPrivacyBlocked}
	}
	if counts.expiring > 0 || counts.missing > 0 {
		return artifactPoll(in, out, counts)
	}
	if in.Ledger == LedgerPartial && validPartial(in.Result) {
		return partialPoll(in, out)
	}
	if !completed && in.HeldTerminalEnabled && counts.failed > 0 && counts.failed == counts.terminalHolds {
		return heldPoll(out, counts)
	}
	return ordinaryPoll(in, out, counts, completed)
}

// intake.py:195-243,414-426,460-480.
func countPollSiblings(siblings []PollSibling) pollCounts {
	var counts pollCounts
	for _, sibling := range siblings {
		recovering, terminalHold := recoveringSibling(sibling), terminalPollHold(sibling)
		counts.recovering = counts.recovering || recovering
		counts.active = counts.active || sibling.Leased || sibling.State == ResultReady || sibling.State == Committed
		counts.operatorOpen = counts.operatorOpen || terminalHold && sibling.OperatorOpen
		counts.erased = counts.erased || sibling.AudioErased
		if sibling.State == Committed {
			counts.committed++
		} else if sibling.AllowanceHeld {
			counts.onAllowance++
		}
		if terminalHold {
			counts.terminalHolds++
		}
		if terminalHold || sibling.State == Held && !recovering {
			counts.failed++
		}
		if sibling.InputExpiring {
			counts.expiring++
		}
		if sibling.ArtifactMissing {
			counts.missing++
		}
	}
	return counts
}

func recoveringSibling(sibling PollSibling) bool {
	return sibling.State == Held &&
		(sibling.Recovery == RecoveryHeld || sibling.Recovery == RecoveryPrepared || sibling.Recovery == RecoveryRunning)
}

func terminalPollHold(sibling PollSibling) bool {
	return sibling.State == Held && sibling.Recovery == RecoveryFailedHeld ||
		sibling.State == Dead && sibling.RetainedReason == RetainedExpired
}

// intake.py:301-303, owner_cancel.py:279-300.
func cancelledPoll(out PhonePoll) PhonePoll {
	if out.Lane == "" {
		out.Lane = FreshLane
	}
	out.Status, out.Reason = PhoneFailed, ReasonOwnerCancelled
	out.FailedSegments = out.TotalSegments
	return out
}

// intake.py:246-267,307-340; sync/deleted_conversation.py:24-48.
func deletedPoll(in PhonePollInput, out PhonePoll) PhonePoll {
	out.Status, out.Reason = PhoneCompleted, ReasonConversationDeleted
	out.TotalSegments = in.Result.TotalSegments
	out.SuccessfulSegments, out.ProcessedSegments = out.TotalSegments, out.TotalSegments
	out.Result = &ContentResult{
		TotalSegments: out.TotalSegments, Errors: []string{}, NewMemories: []string{}, UpdatedMemories: []string{},
	}
	out.IncludeCompletedAt, out.CompletedAt = true, in.CompletedAt
	return out
}

// intake.py:346-383. Expiring inputs take precedence when both types exist.
func artifactPoll(in PhonePollInput, out PhonePoll, counts pollCounts) PhonePoll {
	out.Status, out.Reason = PhoneFailed, ReasonArtifactMissing
	out.ProcessedSegments, out.SuccessfulSegments = counts.committed, counts.committed
	out.FailedSegments = counts.missing
	if counts.expiring > 0 {
		out.FailedSegments = counts.expiring
		out.Errors = []string{workerQuarantined}
	}
	if validPartial(in.Result) {
		out.Result = in.Result
	}
	return out
}

// intake.py:396-413.
func partialPoll(in PhonePollInput, out PhonePoll) PhonePoll {
	out.Status, out.Reason, out.PollAfterMS = PhoneProcessing, ReasonUnitHeld, pollHeld
	out.Result, out.FailedSegments = in.Result, in.Result.HeldSegments
	out.TotalSegments = in.Result.TotalSegments
	out.ProcessedSegments = out.TotalSegments - out.FailedSegments
	out.SuccessfulSegments = out.ProcessedSegments
	return out
}

// intake.py:222-243,423-454.
func heldPoll(out PhonePoll, counts pollCounts) PhonePoll {
	out.Status, out.PollAfterMS = PhoneProcessing, pollSoon
	out.ProcessedSegments, out.FailedSegments = counts.committed, counts.failed
	if counts.operatorOpen || counts.committed+counts.terminalHolds != out.TotalSegments {
		return out
	}
	out.Reason, out.PollAfterMS = ReasonUnitHeld, pollHeld
	out.SuccessfulSegments = counts.committed
	out.Result = &ContentResult{
		TotalSegments: out.TotalSegments, FailedSegments: counts.failed,
		NewMemories: []string{}, UpdatedMemories: []string{}, Errors: []string{},
	}
	return out
}

// intake.py:455-499.
func ordinaryPoll(in PhonePollInput, out PhonePoll, counts pollCounts, completed bool) PhonePoll {
	out.ProcessedSegments, out.FailedSegments = counts.committed, counts.failed
	out.IncludeCompletedAt = true
	if completed {
		out.CompletedAt = in.CompletedAt
		out.TotalSegments, out.SuccessfulSegments = in.Result.TotalSegments, in.Result.TotalSegments
	}
	switch {
	case counts.failed > 0:
		out.Status, out.Errors = PhoneFailed, []string{workerQuarantined}
	case completed:
		out.Status, out.Result = PhoneCompleted, in.Result
		if in.FrameOutcomesEnabled && in.FrameOutcomes != nil {
			result := *in.Result
			result.FrameOutcomes = in.FrameOutcomes
			out.Result = &result
		}
	case counts.recovering || counts.active:
		out.Status, out.PollAfterMS = PhoneProcessing, pollSoon
	default:
		out.Status, out.PollAfterMS = PhoneQueued, pollSoon
	}
	if out.PollAfterMS > 0 && !counts.recovering && counts.onAllowance > 0 &&
		counts.onAllowance+counts.committed == len(in.Siblings) {
		now := in.Now.UTC()
		next := time.Date(now.Year(), now.Month()+1, 1, 0, 0, 0, 0, time.UTC)
		retry := max(0, next.Unix()-now.Unix())
		out.Reason, out.RetryAfter, out.PollAfterMS = ReasonAllowanceHeld, &retry, pollHeld
	}
	return out
}

// backend/database/sync_ledger.py:121-150.
func validCompleted(result *ContentResult) bool {
	return result != nil && !result.HeldAudio && result.FailedSegments == 0 && result.TotalSegments >= 0 &&
		result.Errors != nil && len(result.Errors) == 0 &&
		(result.Outcome == ContentSuccess || result.Outcome == ContentSilence ||
			result.Outcome == "" && result.TotalSegments > 0)
}

// backend/database/sync_ledger.py:153-168.
func validPartial(result *ContentResult) bool {
	return result != nil && !result.HeldAudio && result.Outcome == ContentPartial && result.HeldSegments > 0 &&
		result.HeldSegments == result.FailedSegments && result.HeldSegments <= result.TotalSegments &&
		result.Errors != nil && len(result.Errors) == 0 && result.NewMemories != nil && result.UpdatedMemories != nil
}
