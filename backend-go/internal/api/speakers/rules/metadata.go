// Package rules defines the speaker metadata decisions shared by transaction attempts.
package rules

import (
	"math"
	"slices"
)

// ShouldStampShown accepts only the issued card, including its ordered segment IDs.
// Unrelated updates to the conversation do not invalidate a delivery receipt.
func ShouldStampShown(stored, issued map[string]any, shown bool) bool {
	if shown || len(stored) == 0 {
		return false
	}
	for _, key := range []string{"prompt_id", "evidence_id", "speaker_id"} {
		if !sameBindingValue(stored[key], issued[key]) {
			return false
		}
	}
	a, aList := stored["segment_ids"].([]any)
	b, bList := issued["segment_ids"].([]any)
	if !aList || !bList {
		return stored["segment_ids"] == nil && issued["segment_ids"] == nil
	}
	return slices.EqualFunc(a, b, sameBindingValue)
}

func sameBindingValue(a, b any) bool {
	switch value := a.(type) {
	case string:
		return value == b
	case int64:
		return value == b
	case nil:
		return b == nil
	default:
		return false
	}
}

// NextRevision models the Firestore increment for a changed pin. A person
// without a stored revision starts at revision one before the change.
func NextRevision(row map[string]any) any {
	value, exists := row["revision"]
	switch revision := value.(type) {
	case int64:
		if revision == math.MaxInt64 {
			return revision
		}
		return revision + 1
	case float64:
		return revision + 1
	default:
		if !exists {
			return int64(2)
		}
		return int64(1)
	}
}
