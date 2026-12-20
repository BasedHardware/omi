package entitlements

import (
	"slices"
	"testing"
)

func TestTopFeaturesKeepsFirstSeenOrderOnTies(t *testing.T) {
	summary := Summary{
		Tokens: map[string]Tokens{"z": {Input: 1}, "a": {Output: 1}, "later": {Input: 2, Output: 1}},
		Order:  []string{"z", "a", "later"},
	}
	want := []Feature{{"later", Tokens{Input: 2, Output: 1}, 3},
		{"z", Tokens{Input: 1}, 1}}
	if got := summary.top(2); !slices.Equal(got, want) {
		t.Fatalf("got %+v, want %+v", got, want)
	}
}
