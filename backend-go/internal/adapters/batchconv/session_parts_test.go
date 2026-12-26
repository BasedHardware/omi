package batchconv

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
)

// An empty placeholder that has or had transcript parts is never deleted by the empty cleanup:
// only a full conversation delete takes its parts.
func TestPlaceholderWithTranscriptPartsIsNotUntouched(t *testing.T) {
	row := map[string]any{"status": "processing", "has_content": false}
	if !untouchedPlaceholder(row) {
		t.Fatal("fixture is not an untouched placeholder")
	}
	row[transcriptparts.PresentField] = true
	if untouchedPlaceholder(row) {
		t.Fatal("a row with transcript parts would be deleted without them")
	}
}

func TestPartsEligibilityFollowsPythonExclusions(t *testing.T) {
	segments := []any{map[string]any{"text": "a"}}
	if !partsEligible(map[string]any{}, map[string]any{}, segments) {
		t.Fatal("an ordinary row was excluded")
	}
	for _, stored := range []map[string]any{{"is_locked": true}, {"backfilled": true}, {"v3_backfill_run": "r"}, {"_v3_backfill_run": "r"}, {"v3_backfill_prior": map[string]any{"a": 1}}} {
		if partsEligible(stored, map[string]any{}, segments) {
			t.Fatalf("excluded row %v was admitted", stored)
		}
	}
	if partsEligible(map[string]any{}, map[string]any{}, []any{map[string]any{"recurring_voice_id": "v"}}) {
		t.Fatal("a recurring voice link was admitted")
	}
}
