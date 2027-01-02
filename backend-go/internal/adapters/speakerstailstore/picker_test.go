package speakerstailstore

import (
	"encoding/json"
	"testing"
)

func TestPickerCandidateFields(t *testing.T) {
	v, err := candidate(row{"person_id": "a", "level": nil, "other": true})
	if err != nil {
		t.Fatal(err)
	}
	encoded, err := json.Marshal(v)
	if err != nil || string(encoded) != `{"person_id":"a","level":null}` {
		t.Fatalf("candidate %s: %v", encoded, err)
	}
}

func TestPickerClockAgreement(t *testing.T) {
	clock := agreeing([]clockAnchor{{0, 70}, {1, 69}, {2, -10}, {3, 71}, {4, 72}, {5, 73}, {6, 74}})
	if len(clock) != 6 {
		t.Fatal(clock)
	}
	for instant, want := range map[float64]float64{0: 71, 6: 72, 607: 0} {
		if got := clockShift(clock, instant); got != want {
			t.Errorf("shift at %v = %v, want %v", instant, got, want)
		}
	}
}

func TestPickerTimedWords(t *testing.T) {
	words := timedWords(0, "Don’t, e\u0301 Ａータイ", 0, 6)
	want := []string{"don’t", "é", "ａ", "ー", "タ", "イ"}
	if len(words) != len(want) {
		t.Fatal(words)
	}
	for i, w := range words {
		if w.key != want[i] || w.at != float64(i)+0.5 || (w.weight == 1) != (i >= 3) {
			t.Errorf("word %d = %+v", i, w)
		}
	}
}
