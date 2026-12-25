package rules

import (
	"slices"
	"testing"
	"time"
)

func TestDecideEnrolment(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 1, 15, 0, 0, 0, 0, time.UTC)
	openai := map[string]Fingerprint{"openai": "openai-fp"}
	active := func(seen time.Time, fps map[string]Fingerprint) State {
		return State{Active: true, HasLastSeen: true, LastSeen: seen, Fingerprints: fps}
	}
	for _, tc := range []struct {
		name    string
		present []string
		state   State
		mode    Mode
		want    Result
	}{
		{name: "b1 no headers", state: active(now, openai)},
		{name: "b3 absent document", present: []string{"openai"}},
		{name: "b4 inactive", present: []string{"openai"}, state: State{HasLastSeen: true, LastSeen: now, Fingerprints: openai}},
		{name: "b6 missing or invalid timestamp", present: []string{"openai"}, state: State{Active: true, Fingerprints: openai}},
		{name: "b6 future timestamp", present: []string{"openai"}, state: active(now.Add(time.Second), openai), want: Result{Keys: []string{"openai"}}},
		{name: "b6 inclusive seven days", present: []string{"openai"}, state: active(now.Add(-7*24*time.Hour), openai), want: Result{Keys: []string{"openai"}}},
		{name: "b6 expired heartbeat", present: []string{"openai"}, state: active(now.Add(-7*24*time.Hour-time.Second), openai)},
		{name: "b7 ignores extra headers", present: []string{"openai", "deepgram"}, state: active(now, openai), want: Result{Keys: []string{"openai"}}},
		{name: "b9 missing", present: []string{"anthropic"}, state: active(now, openai), want: Result{Refuse: Missing, Provider: "openai"}},
		{name: "b10 mismatch", present: []string{"openai"}, state: active(now, map[string]Fingerprint{"openai": "wrong"}), want: Result{Refuse: Mismatch, Provider: "openai"}},
		{name: "b11 unknown enrolled provider", present: []string{"openai"}, state: active(now, map[string]Fingerprint{"mistral": "unused"}), want: Result{Refuse: Missing, Provider: "mistral"}},
		{name: "b12 first failure in provider order", present: []string{"openai"}, state: active(now, map[string]Fingerprint{"openai": "wrong", "anthropic": "unused"}), want: Result{Refuse: Missing, Provider: "anthropic"}},
		{name: "b13 malformed", present: []string{"openai"}, state: State{Malformed: true}},
		{name: "b14 mismatch on recovery", present: []string{"openai", "anthropic"}, mode: Recovery, state: active(now, map[string]Fingerprint{"openai": "wrong", "anthropic": "anthropic-fp"})},
		{name: "b14 missing on recovery", present: []string{"deepgram"}, mode: Recovery, state: active(now, openai)},
		{name: "b14 recovery success is sorted", present: []string{"openai", "anthropic"}, mode: Recovery, state: active(now, map[string]Fingerprint{"openai": "openai-fp", "anthropic": "anthropic-fp"}), want: Result{Keys: []string{"anthropic", "openai"}}},
		{name: "b15 empty fingerprints", present: []string{"openai"}, state: active(now, map[string]Fingerprint{})},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := Decide(Input{Present: tc.present, Mode: tc.mode, State: tc.state, Now: now,
				Verify: func(provider string, fp Fingerprint) bool { return fp == Fingerprint(provider+"-fp") }})
			if got.Refuse != tc.want.Refuse || got.Provider != tc.want.Provider ||
				(got.Keys == nil) != (tc.want.Keys == nil) || !slices.Equal(got.Keys, tc.want.Keys) {
				t.Errorf("Decide = %+v, want %+v", got, tc.want)
			}
		})
	}
}
