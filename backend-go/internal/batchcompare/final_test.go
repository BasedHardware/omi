package batchcompare

import (
	"strings"
	"testing"
)

func TestGBSplit(t *testing.T) {
	const owner = "synthetic"
	text := func(words ...string) []string { return FinalText([]byte("fixture"), owner, words) }
	a, b := Capture{"a", 0, 10}, Capture{"b", 20, 30}
	metrics := FinalMetrics{Text: text("Hello there."), SpeechMS: 20, Paid: map[string]int64{"vendor": 2}}
	left := FinalState{Schema: FinalSchema, PolicyDigest: strings.Repeat("a", 64), Case: "split", Uploads: []FinalUpload{{owner, "u", metrics}}, Conversations: []FinalConversation{
		{owner, []Capture{a, b}, metrics},
	}}
	for _, tt := range []struct {
		name string
		edit func(*FinalState)
		want int
	}{
		{"gap in capture order", func(*FinalState) {}, 0},
		{"changed text", func(s *FinalState) { s.Conversations[1].Text = text("hello") }, 2},
		{"wrong text order", func(s *FinalState) {
			s.Conversations[0].Text, s.Conversations[1].Text = s.Conversations[1].Text, s.Conversations[0].Text
		}, 2},
		{"changed speech", func(s *FinalState) { s.Conversations[1].SpeechMS++ }, 2},
		{"changed paid route", func(s *FinalState) { s.Conversations[1].Paid = map[string]int64{"other": 1} }, 2},
		{"changed upload text", func(s *FinalState) { s.Uploads[0].Text = text("Hello") }, 2},
		{"no gap", func(s *FinalState) { s.Conversations[0].Captures[0].StartUS = 10 }, 1},
		{"missing capture", func(s *FinalState) { s.Conversations = s.Conversations[1:] }, 4},
	} {
		t.Run(tt.name, func(t *testing.T) {
			right := FinalState{Schema: left.Schema, PolicyDigest: left.PolicyDigest, Case: left.Case, Uploads: append([]FinalUpload{}, left.Uploads...), Conversations: []FinalConversation{
				{owner, []Capture{b}, FinalMetrics{text("there."), 10, map[string]int64{"vendor": 1}}},
				{owner, []Capture{a}, FinalMetrics{text("Hello"), 10, map[string]int64{"vendor": 1}}},
			}}
			tt.edit(&right)
			first := left
			if tt.name == "no gap" {
				first.Conversations = []FinalConversation{{owner, []Capture{a, right.Conversations[0].Captures[0]}, metrics}}
			}
			for _, r := range []Report{CompareFinal(first, right), CompareFinal(right, first)} {
				if r.InputError || r.GateCount != tt.want || (r.Rules[0].Explained == 1) != (tt.want == 0) {
					t.Fatalf("unexpected result: %+v", r)
				}
			}
		})
	}
}

func TestFinalSameGroupingChecksConversationText(t *testing.T) {
	metrics := FinalMetrics{Text: FinalText([]byte("fixture"), "owner", []string{"Hello"})}
	capture := []Capture{{"chunk", 0, 1}}
	left := FinalState{Schema: FinalSchema, PolicyDigest: strings.Repeat("a", 64), Case: "same", Uploads: []FinalUpload{}, Conversations: []FinalConversation{{"owner", capture, metrics}}}
	right := FinalState{Schema: FinalSchema, PolicyDigest: strings.Repeat("a", 64), Case: "same", Uploads: []FinalUpload{}, Conversations: []FinalConversation{{"owner", capture, FinalMetrics{}}}}
	report := CompareFinal(left, right)
	if report.GateCount != 1 || report.Diffs[0].Class != "text" || report.Rules[0].Explained != 0 {
		t.Fatalf("unexpected report: %+v", report)
	}
}

func TestFinalFirestoreQualification(t *testing.T) {
	t.Parallel()
	input := FinalState{Schema: FinalSchema, PolicyDigest: strings.Repeat("a", 64), Case: "budget", Uploads: []FinalUpload{}, Conversations: []FinalConversation{}}
	if result := CompareFinalWithFirestore(input, input); !result.InputError {
		t.Fatalf("missing meters qualified: %+v", result)
	}
	zero, one, twenty, twentyOne, twentyTwo := uint64(0), uint64(1), uint64(20), uint64(21), uint64(22)
	python, goState := input, input
	python.Firestore = &FirestoreOperations{Reads: &twenty, Writes: &zero}
	goState.Firestore = &FirestoreOperations{Reads: &twentyOne, Writes: &zero}
	if report := CompareFinalWithFirestore(python, goState); report.InputError || report.GateCount != 0 {
		t.Fatalf("inclusive 5%% limit was rejected: %+v", report)
	}
	goState.Firestore = &FirestoreOperations{Reads: &twentyTwo, Writes: &one}
	if report := CompareFinalWithFirestore(python, goState); report.InputError || report.GateCount != 2 {
		t.Fatalf("quiet-outcome match hid the budget overage: %+v", report)
	}
}
