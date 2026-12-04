package rules

import (
	"slices"
)

// ContentOutcome is the result outcome written to the content ledger.
type ContentOutcome string

// Content ledger outcomes.
const (
	ContentSuccess ContentOutcome = "success"
	ContentSilence ContentOutcome = "expected_silence"
	ContentPartial ContentOutcome = "partial"
)

// ContentResult carries the typed public result. The storage edge validates wire types.
type ContentResult struct {
	NewMemories                 []string
	UpdatedMemories             []string
	Errors                      []string
	TotalSegments               int
	FailedSegments              int
	HeldSegments                int
	Outcome                     ContentOutcome
	Reason                      StatusReason
	HeldAudio                   bool
	NoRecoverableSpeechSegments int
	SupersededSegments          int
	DeletedOutputSegments       int
	FrameOutcomes               []FrameOutcome
}

// FrameOutcome is an attributed range supplied by capture evidence.
type FrameOutcome struct {
	CaptureRoot string
	ClockEpoch  int
	Start       int
	End         int
	Status      string
}

// RecoveryState describes the durable recovery facts consumed by settlement and polling.
type RecoveryState string

// Recovery states used by settle and poll.
const (
	RecoveryHeld       RecoveryState = "held"
	RecoveryPrepared   RecoveryState = "prepared"
	RecoveryRunning    RecoveryState = "running"
	RecoveryFailedHeld RecoveryState = "failed_held"
)

// RetainedReason distinguishes retained dead letters from other worker failures.
type RetainedReason string

// Dead-letter reasons that retain custody.
const (
	RetainedExpired  RetainedReason = "held_expired"
	RetainedExpiring RetainedReason = "input_expiring"
)

// PartDisposition records no-text effects that affect the final result.
type PartDisposition string

// Part receipt dispositions used during upload settlement.
const (
	PartAssigned      PartDisposition = ""
	PartSuperseded    PartDisposition = "superseded"
	PartSourceDeleted PartDisposition = "source_deleted"
	PartOutputDeleted PartDisposition = "output_deleted"
)

// VisibleOutput is a privacy-checked canonical destination. Created is false
// when the original destination redirected, even if originally created here.
type VisibleOutput struct {
	ConversationID string
	Created        bool
}

// CompletionPart counts as one receipt even when rollover produced several IDs.
type CompletionPart struct {
	Disposition         PartDisposition
	ConversationDeleted bool
	Outputs             []VisibleOutput
}

// CompletionSibling contains the facts checked under the completion fence.
// Ready is the durable summary receipt after assignment and all follow-up readiness.
type CompletionSibling struct {
	Sibling
	BindingVerified bool
	Ready           bool
	SpeechSeconds   *float64
	Receipts        []CompletionPart
	Recovery        RecoveryState
	OperatorOpen    bool
	RetainedReason  RetainedReason
	EntryPresent    bool
	WorkerResult    bool
	RecoveryOff     bool
	RecoveryStarted bool
	ArtifactMissing bool
	InputExpiring   bool
	// StrictSilence is the adapter's proof of matching job/result identity and
	// an ordinary one-part zero-speech receipt with no output or follow-up debt.
	StrictSilence bool
}

// SettlementInput extends the shared completion contract with readiness and
// custody evidence. Supply snapshots from the current ledger/authority transaction.
type SettlementInput struct {
	Upload        Upload
	Siblings      []CompletionSibling
	Existing      *ContentResult
	RecordOrigin  bool
	NativeRecord  bool
	PartialLedger bool
	PriorCharge   float64
}

// SettlementDecision contains committable ledger fields and subsequent obligations.
// Result is nil while any required sibling is missing or unresolved.
type SettlementDecision struct {
	Result         *ContentResult
	Partial        bool
	ReplayPartial  bool
	Publish        bool
	SpeechSeconds  float64
	UsagePeriod    string
	ZeroSpeech     bool
	ErasedSiblings int
	RetentionIDs   []string
}

// SettleSiblings returns a full result only after every bound sibling is ready
// or has a verified erasure receipt. A partial can settle only terminal holds.
// See projection.py:770-880 and batch_pipeline_projection.py:926-993,1571-1608.
func SettleSiblings(in SettlementInput) SettlementDecision {
	if len(in.Upload.Units) == 0 || len(in.Upload.Units) != len(in.Siblings) {
		return SettlementDecision{}
	}
	out := SettlementDecision{
		UsagePeriod: in.Upload.UsagePeriod,
		ZeroSpeech:  !in.NativeRecord && !in.RecordOrigin && !in.PartialLedger && in.PriorCharge == 0,
	}
	result := ContentResult{Errors: []string{}, NewMemories: []string{}, UpdatedMemories: []string{}}
	var receipts []CompletionPart
	var sourceDeleted, missing bool
	seen := make(map[string]bool, len(in.Siblings))
	for index, sibling := range in.Siblings {
		id := sibling.SegmentID
		if id == "" || seen[id] || id != in.Upload.Units[index].Key.SegmentID || !sibling.BindingVerified {
			return SettlementDecision{}
		}
		seen[id] = true
		if sibling.Erased {
			out.ErasedSiblings++
			out.ZeroSpeech = false
			continue
		}
		out.ZeroSpeech = out.ZeroSpeech && strictSilentSibling(sibling)
		sourceDeleted = sourceDeleted || slices.ContainsFunc(sibling.Receipts, func(part CompletionPart) bool {
			return part.Disposition == PartSourceDeleted
		})
		if siblingHeldWithoutRecovery(sibling) {
			result.HeldSegments++
			missing = missing || sibling.ArtifactMissing
			continue
		}
		if !readyCompletionSibling(sibling) {
			return SettlementDecision{}
		}
		out.SpeechSeconds += *sibling.SpeechSeconds
		out.RetentionIDs = append(out.RetentionIDs, id)
		if sibling.Outcome == NoRecoverableSpeech {
			result.NoRecoverableSpeechSegments++
		}
		receipts = append(receipts, sibling.Receipts...)
	}
	return finishSettlement(in, out, result, receipts, sourceDeleted, missing)
}

// The summary owns speech accounting even when legacy part speech does not
// sum to the worker's overlap-aware total (batch_pipeline_projection.py:982-990,1102-1115).
func readyCompletionSibling(sibling CompletionSibling) bool {
	return sibling.Ready && sibling.Projected != ProjectionHeld && sibling.Projected != ProjectionFenced &&
		!sibling.ArtifactMissing && !sibling.InputExpiring && sibling.SpeechSeconds != nil &&
		finiteNonnegative(*sibling.SpeechSeconds) && len(sibling.Receipts) != 0
}

// See batch_pipeline_projection.py:876-881,932-960.
func strictSilentSibling(sibling CompletionSibling) bool {
	if !sibling.StrictSilence || sibling.Outcome != Silence ||
		sibling.SpeechSeconds == nil || *sibling.SpeechSeconds != 0 || len(sibling.Receipts) != 1 {
		return false
	}
	part := sibling.Receipts[0]
	return part.Disposition == PartAssigned && !part.ConversationDeleted && len(part.Outputs) == 0
}

// See held_terminal.py:27-69. An assignment hold and a worker hold have
// distinct evidence; either remains unresolved while an operator intent is open.
func siblingHeldWithoutRecovery(sibling CompletionSibling) bool {
	if sibling.OperatorOpen {
		return false
	}
	if sibling.Projected == ProjectionHeld {
		return sibling.Recovery == RecoveryHeld
	}
	if sibling.EntryPresent || sibling.WorkerResult {
		return false
	}
	if sibling.State == Dead {
		return sibling.RetainedReason == RetainedExpired || sibling.RetainedReason == RetainedExpiring
	}
	return sibling.State == Held && (sibling.Recovery == RecoveryFailedHeld ||
		sibling.Recovery == RecoveryHeld && sibling.RecoveryOff && !sibling.RecoveryStarted)
}

// See batch_pipeline_projection.py:1037-1101,1448-1489,1618-1640 and projection.py:835-880.
func finishSettlement(in SettlementInput, out SettlementDecision, result ContentResult, receipts []CompletionPart,
	sourceDeleted, missing bool,
) SettlementDecision {
	result.TotalSegments = len(receipts) + result.HeldSegments + out.ErasedSiblings
	result.FailedSegments = result.HeldSegments
	deleted := collectSettlementOutputs(&result, receipts, sourceDeleted)
	out.Partial = result.HeldSegments > 0
	switch {
	case out.Partial:
		if in.Existing != nil && !in.PartialLedger {
			return SettlementDecision{}
		}
		result.Outcome = ContentPartial
		result.DeletedOutputSegments = 0
		out.RetentionIDs = nil
		out.ZeroSpeech = false
		if missing {
			result.Reason = ReasonArtifactMissing
		}
	case len(result.NewMemories)+len(result.UpdatedMemories)+out.ErasedSiblings+
		result.NoRecoverableSpeechSegments+result.SupersededSegments+result.DeletedOutputSegments > 0:
		result.Outcome = ContentSuccess
	default:
		result.Outcome = ContentSilence
	}
	if sourceDeleted {
		result.Reason = ReasonSourceDeleted
	} else if !out.Partial && deleted && len(result.NewMemories)+len(result.UpdatedMemories) == 0 {
		result.Reason = ReasonConversationDeleted
	}
	if in.Existing != nil && !in.PartialLedger {
		if !validCompleted(in.Existing) {
			return SettlementDecision{}
		}
		prior := *in.Existing
		if sourceDeleted {
			prior.NewMemories, prior.UpdatedMemories, prior.Reason = []string{}, []string{}, ReasonSourceDeleted
			prior.FrameOutcomes = nil
		} else if result.DeletedOutputSegments > 0 {
			prior.NewMemories, prior.UpdatedMemories = result.NewMemories, result.UpdatedMemories
			prior.DeletedOutputSegments = result.DeletedOutputSegments
		}
		result = prior
	}
	// An identical partial only reissues the existing fair-use charge chain
	// (batch_pipeline_projection.py:1637-1639,1660-1673).
	out.ReplayPartial = out.Partial && in.PartialLedger && samePartialResult(in.Existing, result)
	out.Result = &result
	out.Publish = !out.Partial && result.Reason != ReasonSourceDeleted
	return out
}

func samePartialResult(previous *ContentResult, result ContentResult) bool {
	return validPartial(previous) && previous.TotalSegments == result.TotalSegments &&
		previous.HeldSegments == result.HeldSegments && previous.Reason == result.Reason &&
		previous.NoRecoverableSpeechSegments == result.NoRecoverableSpeechSegments &&
		previous.SupersededSegments == result.SupersededSegments &&
		previous.DeletedOutputSegments == result.DeletedOutputSegments && previous.FrameOutcomes == nil &&
		slices.Equal(previous.NewMemories, result.NewMemories) && slices.Equal(previous.UpdatedMemories, result.UpdatedMemories)
}

func collectSettlementOutputs(result *ContentResult, receipts []CompletionPart, sourceDeleted bool) bool {
	var deleted bool
	for _, part := range receipts {
		deleted = deleted || part.ConversationDeleted
		switch part.Disposition {
		case PartSuperseded:
			result.SupersededSegments++
		case PartOutputDeleted:
			result.DeletedOutputSegments++
		case PartAssigned, PartSourceDeleted:
		}
		if sourceDeleted {
			continue
		}
		for _, output := range part.Outputs {
			if output.ConversationID == "" {
				continue
			}
			if output.Created {
				result.NewMemories = append(result.NewMemories, output.ConversationID)
			} else {
				result.UpdatedMemories = append(result.UpdatedMemories, output.ConversationID)
			}
		}
	}
	slices.Sort(result.NewMemories)
	slices.Sort(result.UpdatedMemories)
	result.NewMemories = slices.Compact(result.NewMemories)
	result.UpdatedMemories = slices.Compact(result.UpdatedMemories)
	return deleted
}
