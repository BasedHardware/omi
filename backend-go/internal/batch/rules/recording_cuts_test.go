package rules

import "testing"

func TestRecordingCuts(t *testing.T) {
	edges := []float64{1, 1.02, 1.04, 1.06}
	rows := []RecordingWindow{{"a", 1, 1.02}, {"b", 1.02, 1.04}, {"c", 1.04, 1.06}}
	cuts, ok := RecordingCuts(edges, rows, nil, true)
	if !ok || len(cuts) != 3 {
		t.Fatal(cuts)
	}
	for i, c := range cuts {
		if c.First != i || c.Limit != i+1 || c.ID != rows[i].ID {
			t.Fatal(c)
		}
	}
	for _, d := range []RecordingWindow{{"other", 1.01, 1.03}, {"lost", 1, 0}, {"a", 2, 3}} {
		if _, ok := RecordingCuts(edges, rows, []RecordingWindow{d}, true); ok {
			t.Fatal(d)
		}
	}
	if _, ok := RecordingCuts(edges, rows, nil, false); ok {
		t.Fatal("untrusted clock")
	}
	rows[1].Start = 1.01
	if _, ok := RecordingCuts(edges, rows, nil, true); ok {
		t.Fatal("overlap")
	}
}

func TestRecordingCutsServerTime(t *testing.T) {
	rows := []RecordingWindow{{"later", 100.016, 100.039}, {"first", 100.002, 100.016}}
	for _, ahead := range []float64{-0.3, 0.4} {
		edges := []float64{100, 100.01, 100.02, 100.03, 100.04}
		for i, server := range edges {
			phone := server + ahead
			edges[i] = phone - ahead
		}
		got, ok := RecordingCuts(edges, rows, nil, true)
		if !ok || len(got) != 2 || got[0] != (RecordingCut{"first", 0, 2}) || got[1] != (RecordingCut{"later", 2, 4}) {
			t.Fatal(got)
		}
		if _, ok := RecordingCuts(edges, rows, []RecordingWindow{{"gone", 100.015, 100.016}}, true); ok {
			t.Fatal("deleted boundary")
		}
		broken := []RecordingWindow{rows[0], {"first", 100.002, 100.015}}
		if _, ok := RecordingCuts(edges, broken, nil, true); ok {
			t.Fatal("gap")
		}
	}
}
