package rowprep

import "fmt"

// filterSegments is database/recurring_voice_privacy.filter_segments: a segment keeps its
// recurring_voice_id only while the owner still allows that voice to be suggested. It reads
// the owner's suggestable voices only when some segment carries a truthy id. A failed read
// denies every voice; only a spent read budget fails the row.
func filterSegments(segments []any, suggestable func() (map[string]bool, error)) error {
	linked := false
	for _, item := range segments {
		if segment, ok := item.(map[string]any); ok && truthy(segment["recurring_voice_id"]) {
			linked = true
			break
		}
	}
	if !linked {
		return nil
	}
	allowed := map[string]bool{}
	if suggestable != nil {
		read, err := suggestable()
		switch {
		case isBudget(err):
			return fmt.Errorf("rowprep: suggestable voices: %w", err)
		case err == nil:
			allowed = read
		}
	}
	for _, item := range segments {
		segment, ok := item.(map[string]any)
		if !ok {
			continue
		}
		id := segment["recurring_voice_id"]
		if !hashable(id) {
			return fmt.Errorf("rowprep: unhashable recurring_voice_id: %w", errPython)
		}
		if s, ok := id.(string); !ok || !allowed[s] {
			delete(segment, "recurring_voice_id")
		}
	}
	return nil
}
