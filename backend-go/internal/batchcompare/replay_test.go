package batchcompare

import "testing"

func TestPaidReplayCannotOffsetDroppedCallAcrossCheckpoints(t *testing.T) {
	t.Parallel()
	left, right := goldenStream(t), goStream(t)
	// Move one submission between the two leases. Aggregate charges and
	// the final result still agree, but the checkpoints must each balance.
	for _, stream := range [][]Record{left, right} {
		stream[7].Shared["checkpoint"] = "before-retry"
		stream[9].Shared["checkpoint"] = "after-retry"
	}
	right[7].External, right[9].External = right[9].External, right[7].External
	report := Compare(left, right, NoRules{})
	counts := map[string]int{}
	for _, diff := range report.Diffs {
		if diff.Path == "/paid" && diff.Class == "S-paid" {
			counts[diff.Kind] += diff.Count
		}
	}
	if report.InputError || report.GateCount != 2 || counts["missing_in_python"] != 1 || counts["missing_in_go"] != 1 {
		t.Fatalf("cross-checkpoint replay: %+v", report)
	}
	for _, stream := range [][]Record{left, right} {
		stream[9].Shared["checkpoint"] = "before-retry"
	}
	if report := Compare(left, right, NoRules{}); report.InputError || report.GateCount != 0 {
		t.Fatalf("same-checkpoint multiset: %+v", report)
	}
}
