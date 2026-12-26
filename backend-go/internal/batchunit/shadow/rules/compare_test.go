package rules

import (
	"math"
	"testing"
)

type comparisonCase struct {
	name string
	got  Result
	want Verdict
}

func checkComparisons(t *testing.T, id ID, name string, cases []comparisonCase) {
	t.Helper()
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if want := (Result{id, name, tc.want}); tc.got != want {
				t.Fatalf("got %+v, want %+v", tc.got, want)
			}
		})
	}
}

func TestTerminalCoverage(t *testing.T) {
	t.Parallel()
	checkComparisons(t, P1, "terminal-coverage", []comparisonCase{
		{"both terminal", TerminalCoverage(true, true), Match},
		{"Go missing", TerminalCoverage(false, true), GoMissing},
		{"Python missing", TerminalCoverage(true, false), PythonMissing},
		{"both pending", TerminalCoverage(false, false), Unmeasured},
	})
}

func TestTerminalDisposition(t *testing.T) {
	t.Parallel()
	checkComparisons(t, P2, "terminal-disposition", []comparisonCase{
		{"transcribed", TerminalDisposition(Transcribed, Transcribed), Match},
		{"held", TerminalDisposition(Held, Held), Match},
		{"failed", TerminalDisposition(Failed, Failed), Match},
		{"held and failed differ", TerminalDisposition(Held, Failed), DispositionDiff},
		{"pending", TerminalDisposition(Transcribed, ""), Unmeasured},
	})
}

func TestChargedSpeech(t *testing.T) {
	t.Parallel()
	zero, atBoundary, overBoundary, invalid := 0.0, 1.001, 1.00101, math.NaN()
	rounded, large := 1.234, 1e14
	checkComparisons(t, P3, "charged-speech-seconds", []comparisonCase{
		{"decimal boundary rounded down", ChargedSpeech(1.235, &rounded), Match},
		{"past the rounded boundary", ChargedSpeech(math.Nextafter(1.235, 2), &rounded), SpeechDiff},
		{"large adjacent float exceeds tolerance", ChargedSpeech(math.Nextafter(large, math.Inf(1)), &large), SpeechDiff},
		{"explicit zero", ChargedSpeech(0, &zero), Match},
		{"one millisecond inclusive", ChargedSpeech(1, &atBoundary), Match},
		{"more than one millisecond", ChargedSpeech(1, &overBoundary), SpeechDiff},
		{"missing charge", ChargedSpeech(0, nil), Unmeasured},
		{"invalid charge", ChargedSpeech(0, &invalid), Unmeasured},
	})
}

func TestPaidCalls(t *testing.T) {
	t.Parallel()
	one, two, recovery := Calls{1, "provider"}, Calls{2, "provider"}, Calls{0, "provider"}
	checkComparisons(t, P4, "paid-vendor-calls", []comparisonCase{
		{"same frozen route and count", PaidCalls(one, one), Match},
		{"recovery does not add a call", PaidCalls(recovery, recovery), Match},
		{"Go fewer", PaidCalls(one, two), GoFewer},
		{"Go more", PaidCalls(two, one), GoMore},
		{"route differs", PaidCalls(one, Calls{1, "parakeet"}), RouteDiff},
		{"missing route with equal counts", PaidCalls(one, Calls{Count: 1}), Unmeasured},
		{"known excess despite missing route", PaidCalls(two, Calls{Count: 1}), GoMore},
	})
}

func TestVisibleOrdering(t *testing.T) {
	t.Parallel()
	side := []Placement{{"a", "one"}, {"b", "one"}, {"c", "two"}}
	checkComparisons(t, P5, "visible-ordering", []comparisonCase{
		{"relative order within conversations", VisibleOrdering(side, []Placement{{"a", "one"}, {"c", "two"}, {"b", "one"}}), Match},
		{"changed relative order", VisibleOrdering(side, []Placement{{"b", "one"}, {"a", "one"}, {"c", "two"}}), OrderDiff},
		{"changed placement", VisibleOrdering(side, []Placement{{"a", "one"}, {"b", "two"}, {"c", "two"}}), OrderDiff},
		{"conversation missing", VisibleOrdering(side, []Placement{{"a", ""}}), Unmeasured},
		{"projection unavailable", VisibleOrdering(side, nil), Unmeasured},
	})
}

func TestDeletion(t *testing.T) {
	t.Parallel()
	checkComparisons(t, P6, "deletion", []comparisonCase{
		{"both cleared", Deletion(true, true), Match},
		{"neither deleting", Deletion(false, false), Match},
		{"Go missed the block", Deletion(false, true), DeletionDiff},
		{"Go erased a live owner", Deletion(true, false), DeletionDiff},
	})
}

func TestRepairLoopsNeedProofForEachNamedLoop(t *testing.T) {
	t.Parallel()
	var cases []comparisonCase
	for _, loop := range []string{
		"record_seal_repair", "record_seal_cluster_repair", "record_orphan_repair", "record_seal_nojob",
		"record_seal_sweeper", "projection_repair", "projection_discovery", "ready_discovery", "parked_sweep",
	} {
		cases = append(cases, comparisonCase{loop, RepairLoops(loop, true, true), Match},
			comparisonCase{loop + " without proof", RepairLoops(loop, true, false), NotApplicable},
			comparisonCase{loop + " user-visible", RepairLoops(loop, false, true), NotApplicable})
	}
	cases = append(cases, comparisonCase{"unlisted loop", RepairLoops("other", true, true), NotApplicable})
	checkComparisons(t, DR1, "repair-loops-not-ported", cases)
}

func TestServerSideUnitSizingKeepsUploadEvidenceStrict(t *testing.T) {
	t.Parallel()
	one, two := 1.0, 2.0
	upload := UploadEvidence{[]WordEvidence{{"a", "one"}, {"b", "one"}}, &one}
	checkComparisons(t, DR2, "server-side-unit-sizing", []comparisonCase{
		{"same ordered upload", ServerSideUnitSizing(upload, upload), Match},
		{"reordered words", ServerSideUnitSizing(upload, UploadEvidence{[]WordEvidence{{"b", "one"}, {"a", "one"}}, &one}), TranscriptDiff},
		{"words lost", ServerSideUnitSizing(upload, UploadEvidence{[]WordEvidence{}, &one}), TranscriptDiff},
		{"placement differs", ServerSideUnitSizing(upload, UploadEvidence{[]WordEvidence{{"a", "one"}, {"b", "two"}}, &one}), PlacementDiff},
		{"speech differs", ServerSideUnitSizing(upload, UploadEvidence{upload.Words, &two}), SpeechDiff},
		{"usage unavailable", ServerSideUnitSizing(upload, UploadEvidence{Words: upload.Words}), Unmeasured},
		{"transcript unavailable", ServerSideUnitSizing(upload, UploadEvidence{}), Unmeasured},
	})
}

func TestSilenceOmissionNeedsProofAndZeroCharge(t *testing.T) {
	t.Parallel()
	zero, one := 0.0, 1.0
	checkComparisons(t, DR3, "silence-dropped-at-admission", []comparisonCase{
		{"proved silent", SilenceDropped(true, true, true, false, &zero), Match},
		{"unproved silence", SilenceDropped(true, true, false, false, &zero), NotApplicable},
		{"usage unavailable", SilenceDropped(true, true, true, false, nil), Unmeasured},
		{"charged for silence", SilenceDropped(true, true, true, false, &one), SpeechDiff},
		{"Python kept words", SilenceDropped(true, true, true, true, &zero), TranscriptDiff},
		{"unit present on both sides", SilenceDropped(false, true, true, false, &zero), NotApplicable},
	})
}

func TestGoOwnedFieldsRequireRollbackProof(t *testing.T) {
	t.Parallel()
	checkComparisons(t, DR4, "go-owned-fields", []comparisonCase{
		{"proved internal field", GoOwnedFields(true, true), Match},
		{"no rollback proof", GoOwnedFields(true, false), NotApplicable},
		{"visible field", GoOwnedFields(false, true), NotApplicable},
	})
}

func TestCommitSequenceKeepsVisibleEffectsStrict(t *testing.T) {
	t.Parallel()
	side := []Placement{{"a", "one"}, {"b", "one"}}
	checkComparisons(t, DR5, "commit-sequence-internal", []comparisonCase{
		{"internal commit differences with same visible order", CommitSequence(side, side), Match},
		{"late capture changes placement", CommitSequence(side, []Placement{{"a", "one"}, {"b", "two"}}), OrderDiff},
		{"late capture changes order", CommitSequence(side, []Placement{{"b", "one"}, {"a", "one"}}), OrderDiff},
		{"missing projection", CommitSequence(side, nil), Unmeasured},
	})
}

func TestRetryTimingKeepsCallsAndDispositionStrict(t *testing.T) {
	t.Parallel()
	one, two := Calls{1, "provider"}, Calls{2, "provider"}
	checkComparisons(t, DR6, "retry-timing", []comparisonCase{
		{"both strict rules match", RetryTiming(Transcribed, Transcribed, one, one), Match},
		{"paid calls increase", RetryTiming(Transcribed, Transcribed, two, one), GoMore},
		{"paid calls decrease", RetryTiming(Transcribed, Transcribed, one, two), GoFewer},
		{"disposition changed", RetryTiming(Held, Transcribed, one, one), DispositionDiff},
		{"unknown disposition", RetryTiming("", Transcribed, one, one), Unmeasured},
	})
}
