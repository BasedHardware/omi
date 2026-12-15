package batchcompare

import (
	"testing"
	"time"
)

func rolloutFixture() RolloutEvidence {
	at := time.Date(2026, 12, 14, 8, 0, 0, 0, time.UTC)
	return RolloutEvidence{
		Units: map[string][]RolloutSettlement{
			"a": {{Outcome: "retry", At: at}, {Outcome: "settled", At: at.Add(time.Second)}, {Outcome: "settled", At: at.Add(time.Minute)}},
			"b": {{Outcome: "failed", At: at}},
		},
		CostObservedUnits: []string{"a", "b"},
		Operations: []RolloutOperation{
			{Receipt: "direct", Kind: "reads", Count: 2, Units: []string{"a"}},
			{Receipt: "retry", Kind: "reads", Count: 1, Units: []string{"a"}},
			{Receipt: "shared", Kind: "writes", Count: 3, Units: []string{"b", "a"}},
			{Receipt: "shared", Kind: "writes", Count: 3, Units: []string{"a", "b"}},
		},
		Billed: &FirestoreOperations{Reads: new(uint64(3)), Writes: new(uint64(3))},
		Summaries: map[string][]RolloutSummary{
			"close": {
				{CaptureEnd: at, Finished: at, Durable: at.Add(3 * time.Minute)},
				{CaptureEnd: at, Finished: at, Durable: at.Add(25 * time.Second)},
			},
		},
	}
}

func TestRolloutReconcilesCostAndKeepsFirstSuccessfulEvents(t *testing.T) {
	report, err := CompareRollout(rolloutFixture(), rolloutFixture())
	if err != nil || !report.CostQualified || !report.LatencyQualified {
		t.Fatalf("qualified replay = %+v, %v", report, err)
	}
	got := report.Go
	if got.Completed != 1 || got.Failed != 1 || got.CompletedCost != (RolloutCosts{3, 2}) ||
		got.FailedCost != (RolloutCosts{0, 1}) || got.Observed != (RolloutCosts{3, 3}) {
		t.Fatalf("replay costs = %+v", got)
	}
	if got.Summaries != 1 || got.Buckets[0] != 1 || got.Buckets[len(got.Buckets)-1] != 1 {
		t.Fatalf("first durable summary sample = %+v", got)
	}
	if got.ReadsPerCompleted == nil || *got.ReadsPerCompleted != 3 ||
		got.WritesPerCompleted == nil || *got.WritesPerCompleted != 2 {
		t.Fatalf("completed unit ratios = %+v", got)
	}
}

func TestRolloutFailsClosedOnUnmatchedUnitsUnreconciledBillingOrClocks(t *testing.T) {
	for _, tc := range []struct {
		name          string
		edit          func(*RolloutEvidence)
		cost, latency bool
	}{
		{"open unit", func(e *RolloutEvidence) { e.Units["a"] = e.Units["a"][:1] }, false, true},
		{"missing billed reads", func(e *RolloutEvidence) { e.Billed.Reads = nil }, false, true},
		{"missing observed operations", func(e *RolloutEvidence) { e.Operations = e.Operations[1:] }, false, true},
		{"unattributed retries", func(e *RolloutEvidence) { e.Operations[0].Units = nil }, false, true},
		{"failed unit lacks cost coverage", func(e *RolloutEvidence) { e.CostObservedUnits = []string{"a"} }, false, true},
		{"silent histogram", func(e *RolloutEvidence) { e.Summaries = nil }, true, false},
		{"different finish", func(e *RolloutEvidence) {
			e.Summaries["close"][1].Finished = e.Summaries["close"][1].Finished.Add(time.Second)
		}, true, false},
		{"different canonical close", func(e *RolloutEvidence) {
			e.Summaries["close"][1].CaptureEnd = e.Summaries["close"][1].CaptureEnd.Add(time.Second)
			e.Summaries["close"][1].Finished = e.Summaries["close"][1].CaptureEnd
		}, true, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			left, right := rolloutFixture(), rolloutFixture()
			tc.edit(&right)
			report, err := CompareRollout(left, right)
			if err != nil || report.CostQualified != tc.cost || report.LatencyQualified != tc.latency {
				t.Fatalf("coverage = %+v, %v", report, err)
			}
			if !tc.cost && (report.Go.ReadsPerCompleted != nil || report.Go.WritesPerCompleted != nil) {
				t.Fatal("published ratios with incomplete cost evidence")
			}
		})
	}
}

func TestRolloutRejectsConflictingBilledReceipt(t *testing.T) {
	left, right := rolloutFixture(), rolloutFixture()
	right.Operations[3].Count++
	if _, err := CompareRollout(left, right); err == nil {
		t.Fatal("reckoned a conflicting operation receipt")
	}
}
