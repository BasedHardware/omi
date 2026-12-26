package supportadmin

import (
	"fmt"
	"maps"
	"testing"
	"time"
)

func TestReadTimeFairUseDecay(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 11, 8, 0, 0, 0, time.UTC)
	quiet := 24 * time.Hour
	for _, test := range []struct {
		name   string
		fields map[string]any
		decay  bool
		want   map[string]any
	}{
		{"active restrict", map[string]any{"stage": "restrict", "restrict_until": now}, true, nil},
		{"legacy restrict", map[string]any{"stage": "restrict"}, false,
			map[string]any{"stage": "throttle", "restrict_until": nil, "updated_at": now}},
		{"decay restrict", map[string]any{"stage": "restrict", "restrict_until": now.Add(-time.Second)}, true,
			map[string]any{"stage": "throttle", "restrict_until": nil, "updated_at": now, "stage_entered_at": now,
				"warning_until": nil, "throttle_until": now.Add(quiet)}},
		{"decay throttle", map[string]any{"stage": "throttle", "throttle_until": now.Add(-time.Second)}, true,
			map[string]any{"stage": "warning", "throttle_until": nil, "updated_at": now, "stage_entered_at": now,
				"warning_until": now.Add(quiet)}},
		{"decay disabled", map[string]any{"stage": "throttle", "throttle_until": now.Add(-time.Second)}, false, nil},
		{"unanchored legacy warning", map[string]any{"stage": "warning"}, true,
			map[string]any{"warning_until": now.Add(quiet), "updated_at": now}},
		{"expired legacy warning", map[string]any{"stage": "warning", "last_violation_at": now.Add(-quiet - time.Second)}, true,
			map[string]any{"stage": "none", "warning_until": nil, "updated_at": now, "stage_entered_at": now}},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()
			got := expiryPatch(FairState{Fields: test.fields}, now, Config{DecayEnabled: test.decay, QuietPeriod: quiet})
			if !maps.Equal(got, test.want) {
				t.Fatalf("expiry patch %v, want %v", got, test.want)
			}
		})
	}
}

func TestPythonDecimalRounding(t *testing.T) {
	t.Parallel()
	if hours(18000) != 0.01 || hours(54000) != 0.01 || percent(1, 2000) != 0.1 {
		t.Fatal("usage differs from Python round")
	}
}

func TestFairUseEventLeavesOutClassifierText(t *testing.T) {
	t.Parallel()
	got := fairEventFields(map[string]any{"case_ref": "FU-1", "classifier": map[string]any{
		"misuse_score": 0.8, "usage_type": "audiobook", "confidence": 0.9, "reasoning": "SECRET",
		"evidence": []any{map[string]any{"conversation_id": "c1", "title": "SECRET", "reason": "SECRET"}},
	}})
	want := map[string]any{"case_ref": "FU-1", "classifier": map[string]any{
		"misuse_score": 0.8, "usage_type": "audiobook", "confidence": 0.9,
		"evidence": []map[string]any{{"conversation_id": "c1"}},
	}}
	if fmt.Sprint(got) != fmt.Sprint(want) { // Maps print with sorted keys.
		t.Fatalf("event %v, want %v", got, want)
	}
}

func TestStatusNumericTypes(t *testing.T) {
	t.Parallel()
	for v, want := range map[float64]string{0: "0.0", 2: "2.0", 0.25: "0.25"} {
		if got := decimal(v).String(); got != want {
			t.Errorf("got %s, want %s", got, want)
		}
	}
}
