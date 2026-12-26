// Package rules compares observable batch outcomes and describes when a named
// internal divergence can be ignored. Its inputs are facts, never raw transcripts.
package rules

import (
	"math"
	"slices"
)

// Verdict is a reportable comparison outcome.
type Verdict string

// Comparison outcomes. Insufficient evidence is never scored as parity.
const (
	Match           Verdict = "match"
	GoMissing       Verdict = "go_missing"
	PythonMissing   Verdict = "py_missing"
	DispositionDiff Verdict = "disp_diff"
	SpeechDiff      Verdict = "speech_diff"
	GoFewer         Verdict = "go_fewer"
	GoMore          Verdict = "go_more"
	RouteDiff       Verdict = "route_diff"
	OrderDiff       Verdict = "order_diff"
	DeletionDiff    Verdict = "del_diff"
	TranscriptDiff  Verdict = "transcript_diff"
	PlacementDiff   Verdict = "placement_diff"
	Unmeasured      Verdict = "unmeasured"
	NotApplicable   Verdict = "not_applicable"
)

// ID is the stable identity of a parity or divergence rule.
type ID string

// Rule identities from section 6 of the batch shadow design.
const (
	P1 ID = "P1"
	P2 ID = "P2"
	P3 ID = "P3"
	P4 ID = "P4"
	P5 ID = "P5"
	P6 ID = "P6"

	DR1 ID = "DR-1"
	DR2 ID = "DR-2"
	DR3 ID = "DR-3"
	DR4 ID = "DR-4"
	DR5 ID = "DR-5"
	DR6 ID = "DR-6"
)

// Result reports one rule's verdict. The comparator never applies a divergence
// implicitly to a strict result.
type Result struct {
	ID      ID
	Name    string
	Verdict Verdict
}

// TerminalCoverage compares one ledger segment's terminal state on each side.
func TerminalCoverage(goTerminal, pythonTerminal bool) Result {
	verdict := Unmeasured
	switch {
	case goTerminal && pythonTerminal:
		verdict = Match
	case pythonTerminal:
		verdict = GoMissing
	case goTerminal:
		verdict = PythonMissing
	}
	return Result{P1, "terminal-coverage", verdict}
}

// Disposition classifies a unit by its observable result. The zero value is unknown.
type Disposition string

// Dispositions comparable across the two implementations.
const (
	Transcribed Disposition = "transcribed"
	Held        Disposition = "held"
	Failed      Disposition = "failed"
)

// TerminalDisposition compares normalized Go done/held/parked and Python
// committed/held/quarantined/dead states. Pending states have no disposition.
func TerminalDisposition(goSide, python Disposition) Result {
	verdict := DispositionDiff
	if !knownDisposition(goSide) || !knownDisposition(python) {
		verdict = Unmeasured
	} else if goSide == python {
		verdict = Match
	}
	return Result{P2, "terminal-disposition", verdict}
}

func knownDisposition(side Disposition) bool {
	return side == Transcribed || side == Held || side == Failed
}

// ChargedSpeech compares the sum of done, non-exempt Go units with Python's
// upload-level usage commitment. Nil Python seconds means the ledger has no charge fact.
func ChargedSpeech(goSeconds float64, pythonSeconds *float64) Result {
	verdict := Unmeasured
	if pythonSeconds != nil && validSeconds(goSeconds) && validSeconds(*pythonSeconds) {
		verdict = SpeechDiff
		// The stored endpoints and the sum can round in opposite directions.
		// Allow one ULP at the boundary when floats can resolve a millisecond.
		lower := min(goSeconds, *pythonSeconds)
		upper := lower + 0.001
		if next := math.Nextafter(upper, math.Inf(1)); next-upper < 0.001 {
			upper = next
		}
		if max(goSeconds, *pythonSeconds) <= upper {
			verdict = Match
		}
	}
	return Result{P3, "charged-speech-seconds", verdict}
}

func validSeconds(seconds float64) bool {
	return seconds >= 0 && !math.IsInf(seconds, 0)
}

// Calls contains comparable billable-operation counts on the frozen route. The
// Go side is modeled in this slice; recovery-only work has a count of zero.
type Calls struct {
	Count int
	Route string
}

// PaidCalls compares billable work. A different frozen route with equal call
// counts still differs. A greater Go count remains go_more on any route.
func PaidCalls(goSide, python Calls) Result {
	verdict := Match
	switch {
	case goSide.Count < 0 || python.Count < 0:
		verdict = Unmeasured
	case goSide.Count > python.Count:
		verdict = GoMore
	case goSide.Count < python.Count:
		verdict = GoFewer
	case goSide.Route == "" || python.Route == "":
		verdict = Unmeasured
	case goSide.Route != python.Route:
		verdict = RouteDiff
	}
	return Result{P4, "paid-vendor-calls", verdict}
}

// Placement identifies one segment's location in the visible conversation.
// Pass each side in its visible order, with nil indicating missing evidence.
type Placement struct {
	Segment      string
	Conversation string
}

// VisibleOrdering compares conversation placement and per-conversation order.
func VisibleOrdering(goSide, python []Placement) Result {
	return Result{P5, "visible-ordering", ordering(goSide, python)}
}

func ordering(goSide, python []Placement) Verdict {
	if goSide == nil || python == nil {
		return Unmeasured
	}
	goConversations, goOK := conversations(goSide)
	pyConversations, pyOK := conversations(python)
	if !goOK || !pyOK {
		return Unmeasured
	}
	if len(goConversations) != len(pyConversations) {
		return OrderDiff
	}
	for conversation, segments := range goConversations {
		if !slices.Equal(segments, pyConversations[conversation]) {
			return OrderDiff
		}
	}
	return Match
}

func conversations(side []Placement) (map[string][]string, bool) {
	byConversation := make(map[string][]string)
	for _, unit := range side {
		if unit.Segment == "" || unit.Conversation == "" {
			return nil, false
		}
		byConversation[unit.Conversation] = append(byConversation[unit.Conversation], unit.Segment)
	}
	return byConversation, true
}

// Deletion compares the Python block with Go's completed hold and erase.
func Deletion(goErased, pythonBlocked bool) Result {
	verdict := Match
	if goErased != pythonBlocked {
		verdict = DeletionDiff
	}
	return Result{P6, "deletion", verdict}
}

// RepairLoops accepts only internal artifacts specific to a listed Python repair
// loop, and only after its race and replacement transaction have been proved.
func RepairLoops(loop string, internalArtifact, transactionProved bool) Result {
	verdict := NotApplicable
	switch loop {
	case "record_seal_repair", "record_seal_cluster_repair", "record_orphan_repair",
		"record_seal_nojob", "record_seal_sweeper", "projection_repair", "projection_discovery",
		"ready_discovery", "parked_sweep":
		if internalArtifact && transactionProved {
			verdict = Match
		}
	}
	return Result{DR1, "repair-loops-not-ported", verdict}
}

// WordEvidence gives equality-comparable evidence for one word across the two
// implementations. Digest is a token digest, never a stored transcript.
type WordEvidence struct {
	Digest, Conversation string
}

// UploadEvidence is the evidence ordered by capture time across the whole upload.
// Nil Words means unavailable. An empty but nonnil slice proves no words.
type UploadEvidence struct {
	Words   []WordEvidence
	Seconds *float64
}

// ServerSideUnitSizing compares the whole upload's words, their order and
// placement, and charged seconds for different internal unit boundaries.
func ServerSideUnitSizing(goSide, python UploadEvidence) Result {
	return Result{DR2, "server-side-unit-sizing", compareUpload(goSide, python)}
}

func compareUpload(goSide, python UploadEvidence) Verdict {
	if goSide.Words == nil || python.Words == nil {
		return Unmeasured
	}
	if len(goSide.Words) != len(python.Words) {
		return TranscriptDiff
	}
	for i, word := range goSide.Words {
		other := python.Words[i]
		if word.Digest == "" || other.Digest == "" || word.Conversation == "" || other.Conversation == "" {
			return Unmeasured
		}
		if word.Digest != other.Digest {
			return TranscriptDiff
		}
		if word.Conversation != other.Conversation {
			return PlacementDiff
		}
	}
	if goSide.Seconds == nil {
		return Unmeasured
	}
	return ChargedSpeech(*goSide.Seconds, python.Seconds).Verdict
}

// SilenceDropped compares a Go omission to Python's recorded empty or no-speech
// disposition. Both explicit zero-speech evidence and zero charged seconds are required.
func SilenceDropped(goOmitted, pythonEmpty, strictZero, pythonHasWords bool, pythonSeconds *float64) Result {
	verdict := NotApplicable
	switch {
	case !goOmitted || !pythonEmpty:
		return Result{DR3, "silence-dropped-at-admission", NotApplicable}
	case pythonHasWords:
		verdict = TranscriptDiff
	case pythonSeconds == nil || !validSeconds(*pythonSeconds):
		verdict = Unmeasured
	case *pythonSeconds != 0:
		verdict = SpeechDiff
	case strictZero:
		verdict = Match
	}
	return Result{DR3, "silence-dropped-at-admission", verdict}
}

// GoOwnedFields accepts an internal queue field only for a document type with
// proven rollback-read compatibility.
func GoOwnedFields(queueInternal, rollbackReadProved bool) Result {
	verdict := NotApplicable
	if queueInternal && rollbackReadProved {
		verdict = Match
	}
	return Result{DR4, "go-owned-fields", verdict}
}

// CommitSequence ignores Python's log_sequence, previous_segment_id and
// late_capture metadata (backend/utils/batch_pipeline/merge.py:946-978).
// Their effects remain visible in the placement and order inputs.
func CommitSequence(goSide, python []Placement) Result {
	return Result{DR5, "commit-sequence-internal", ordering(goSide, python)}
}

// RetryTiming ignores the retry timestamps and requires both strict dispositions
// and paid-call counts to match.
func RetryTiming(goSide, python Disposition, goCalls, pythonCalls Calls) Result {
	verdict := PaidCalls(goCalls, pythonCalls).Verdict
	if verdict == Match {
		verdict = TerminalDisposition(goSide, python).Verdict
	}
	return Result{DR6, "retry-timing", verdict}
}
