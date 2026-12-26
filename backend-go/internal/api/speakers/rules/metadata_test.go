package rules

import (
	"maps"
	"math"
	"testing"
)

func TestShouldStampShown(t *testing.T) {
	issued := map[string]any{"prompt_id": "p", "speaker_id": int64(0), "evidence_id": "e", "segment_ids": []any{"a", "b"}}
	stored := maps.Clone(issued)
	stored["answered"] = "skip"
	if !ShouldStampShown(stored, issued, false) || ShouldStampShown(stored, issued, true) || ShouldStampShown(nil, issued, false) {
		t.Fatal("expected one stamp for the issued card")
	}
	for key, changed := range map[string]any{"prompt_id": "other", "speaker_id": int64(1), "evidence_id": "other", "segment_ids": []any{"b", "a"}} {
		other := maps.Clone(stored)
		other[key] = changed
		if ShouldStampShown(other, issued, false) {
			t.Errorf("accepted changed %s", key)
		}
		delete(other, key)
		if ShouldStampShown(other, issued, false) {
			t.Errorf("accepted missing %s", key)
		}
	}
}

func TestNextRevision(t *testing.T) {
	for _, tc := range []struct {
		row  map[string]any
		want any
	}{
		{nil, int64(2)},
		{map[string]any{"revision": nil}, int64(1)},
		{map[string]any{"revision": int64(7)}, int64(8)},
		{map[string]any{"revision": int64(math.MaxInt64)}, int64(math.MaxInt64)},
		{map[string]any{"revision": 1.5}, 2.5},
	} {
		if got := NextRevision(tc.row); got != tc.want {
			t.Errorf("NextRevision(%v) = %v, want %v", tc.row, got, tc.want)
		}
	}
}
