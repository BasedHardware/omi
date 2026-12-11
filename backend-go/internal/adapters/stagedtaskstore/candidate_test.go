package stagedtaskstore

import (
	"math"
	"strings"
	"testing"
)

func TestEvidenceMetadata(t *testing.T) {
	for key, value := range map[string]any{
		"version": strings.Repeat("x", 129), "excerpt_hash": strings.Repeat("A", 64),
		"transcript_segment_ids": []any{"bad/id"}, "start_seconds": -1.0, "end_seconds": math.Inf(1),
	} {
		if evidenceRef(map[string]any{"kind": "conversation", "id": "c", "scope": "canonical", key: value}) != nil {
			t.Errorf("accepted invalid %s", key)
		}
	}
	raw := map[string]any{"kind": "conversation", "id": "c", "scope": "canonical", "start_seconds": "1.5", "end_seconds": int64(1)}
	if evidenceRef(raw) != nil {
		t.Error("accepted reversed evidence interval")
	}
	raw["end_seconds"] = "1.5"
	raw["excerpt_hash"] = strings.Repeat("a", 64)
	raw["transcript_segment_ids"] = []any{"s1"}
	if ref := evidenceRef(raw); ref["start_seconds"] != 1.5 || ref["end_seconds"] != 1.5 {
		t.Errorf("valid interval = %v", ref)
	}
}

func TestDueMetadata(t *testing.T) {
	for key, value := range map[string]any{"expression": strings.Repeat("a", 513), "year_basis": "unknown", "reason": strings.Repeat("r", 129)} {
		if applyDue(map[string]any{"due": map[string]any{"kind": "none", key: value}}) {
			t.Errorf("accepted invalid %s", key)
		}
	}
	if !applyDue(map[string]any{"due": map[string]any{"kind": "date", "date": "2026-12-11", "timezone": "UTC", "year_basis": "spoken"}}) {
		t.Error("rejected spoken year")
	}
}
