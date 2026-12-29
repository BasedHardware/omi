package conversationviews

import "strings"

// present is backend/utils/conversations/summary_delivery.py present().
func (note storedNote) present() bool {
	if strings.TrimSpace(note.Overview) != "" {
		return true
	}
	for _, item := range note.Sections {
		if section, ok := item.(map[string]any); ok {
			if body, ok := section["body_markdown"].(string); ok && strings.TrimSpace(body) != "" {
				return true
			}
		}
	}
	return false
}

// truthy is Python's bool() for a Firestore value.
func truthy(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case int64:
		return v != 0
	case float64:
		return v != 0
	case []any:
		return len(v) != 0
	case map[string]any:
		return len(v) != 0
	case []byte:
		return len(v) != 0
	}
	return true
}
