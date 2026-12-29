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
