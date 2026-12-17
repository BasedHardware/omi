package rules

import (
	"math"
	"slices"
	"testing"
	"time"
)

func TestMergeRangesOrdersAndRefusesOverlapWithinARevision(t *testing.T) {
	first := []RecordRange{{300, 600, 1}, {0, 300, 1}}
	got, ok := MergeRanges(first, []RecordRange{{0, 300, 1}, {0, 900, 2}})
	want := []RecordRange{{0, 300, 1}, {0, 900, 2}, {300, 600, 1}}
	if !ok || !slices.Equal(got, want) {
		t.Fatal(got, ok)
	}
	for name, offered := range map[string][]RecordRange{
		"same revision overlap": {{200, 400, 1}},
		"empty":                 {{5, 5, 1}},
		"reversed":              {{6, 5, 1}},
		"no revision":           {{700, 800, 0}},
		"nan":                   {{math.NaN(), 1, 1}},
		"infinite":              {{0, math.Inf(1), 3}},
	} {
		if _, ok := MergeRanges(first, offered); ok {
			t.Errorf("%s: merged", name)
		}
	}
	many := make([]RecordRange, MaxRecordRanges+1)
	for i := range many {
		many[i] = RecordRange{float64(i), float64(i) + 1, 1}
	}
	if _, ok := MergeRanges(nil, many); ok {
		t.Error("range count is bounded")
	}
	if got, ok := MergeRanges(nil, nil); !ok || len(got) != 0 {
		t.Error("no ranges is valid")
	}
}

func TestCoveredNeedsOneRangeToHoldTheUnit(t *testing.T) {
	ranges := []RecordRange{{0, 300, 1}, {300, 600, 1}}
	if !Covered(ranges, 0, 300) || !Covered(ranges, 300, 600+1.0/32000) || Covered(ranges, 250, 350) ||
		Covered(ranges, 600, 601) || Covered(nil, 0, 1) {
		t.Fatal("coverage")
	}
}

func TestFinishedSessionPublishesWithoutDebounce(t *testing.T) {
	start := time.Unix(100, 0)
	last := start.Add(time.Second)
	if Publish(start.Add(2*time.Second), start, last, false, true).Due ||
		Publish(start.Add(2*time.Second), start, last, true, false).Due {
		t.Fatal("an unfinished or undrained session waits for quiet")
	}
	if got := Publish(start.Add(2*time.Second), start, last, true, true); !got.Due || !got.At.Equal(start) {
		t.Fatal("a finished, drained session is due at once")
	}
	if Publish(start, time.Time{}, last, true, true).Due {
		t.Fatal("a clean session never publishes")
	}
	if !SummaryDue(start, start, true) || SummaryDue(start, start, false) || !SummaryDue(start.Add(SummaryIdle), start, false) {
		t.Fatal("summary idle")
	}
}
