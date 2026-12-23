package rules

import (
	"strings"
	"time"
	"unicode"
	"unicode/utf8"
)

// ActionItem is the response-model projection used in both list and sync mode.
type ActionItem struct {
	ID             string  `json:"id"`
	Description    string  `json:"description"`
	Completed      bool    `json:"completed"`
	CreatedAt      *string `json:"created_at"`
	DueAt          *string `json:"due_at"`
	CompletedAt    *string `json:"completed_at"`
	ConversationID *string `json:"conversation_id"`
	Owner          *string `json:"owner"`
	Source         string  `json:"source"`
	UpdatedAt      *string `json:"updated_at"`
	Deleted        *bool   `json:"deleted"`
}

// Truthy applies the Python truth test to stored Firestore values.
func Truthy(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case int64:
		return v != 0
	case int:
		return v != 0
	case float64:
		return v != 0
	case []byte:
		return len(v) != 0
	case []any:
		return len(v) != 0
	case []string:
		return len(v) != 0
	case map[string]any:
		return len(v) != 0
	default:
		return true
	}
}

// Strip matches Python str.strip, including the ASCII information separators.
func Strip(s string) string {
	return strings.TrimFunc(s, func(r rune) bool { return unicode.IsSpace(r) || r >= 0x1c && r <= 0x1f })
}

// ProjectActionItem applies the read defaults to stored or already prepared rows.
func ProjectActionItem(row map[string]any, sync bool) (ActionItem, bool) {
	id, ok := textField(row, "id")
	if !ok {
		return ActionItem{}, false
	}
	description := ""
	if Truthy(row["description"]) {
		description, ok = row["description"].(string)
		if !ok {
			return ActionItem{}, false
		}
	}
	if Truthy(row["is_locked"]) && utf8.RuneCountInString(description) > 70 {
		description = string([]rune(description)[:70]) + "..."
	}
	done := Truthy(row["completed"])
	if row["completed"] == nil {
		done = row["status"] == "completed"
	}
	item := ActionItem{ID: id, Description: description, Completed: done, Source: actionSource(row)}
	if owner, ownerOK := row["owner"].(string); ownerOK {
		item.Owner = &owner
	}
	created, cOK := rowDate(row["created_at"])
	due, dOK := rowDate(row["due_at"])
	completed, fOK := rowDate(row["completed_at"])
	item.CreatedAt, item.DueAt, item.CompletedAt = created, due, completed
	if raw := row["conversation_id"]; raw != nil {
		text, valid := raw.(string)
		if !valid {
			return ActionItem{}, false
		}
		item.ConversationID = &text
	}
	if sync {
		item.UpdatedAt, ok = rowDate(row["updated_at"])
		if Truthy(row["deleted"]) {
			flag := true
			item.Deleted = &flag
		}
	}
	return item, ok && cOK && dOK && fOK
}

func textField(row map[string]any, field string) (string, bool) {
	value, exists := row[field]
	if !exists {
		return "", true
	}
	text, ok := value.(string)
	return text, ok
}

func actionSource(row map[string]any) string {
	if _, present := row["source"]; !present {
		return "legacy"
	}
	if source, ok := row["source"].(string); ok && Strip(source) != "" {
		return source
	}
	if Truthy(row["conversation_id"]) {
		return "conversation"
	}
	return "unknown"
}

func rowDate(value any) (*string, bool) {
	var date DateTime
	var ok bool
	switch raw := value.(type) {
	case nil:
		return nil, true
	case time.Time:
		date, ok = DateTime{Time: raw.UTC(), Aware: true}, true
	case string:
		// prepare_action_item_for_read drops malformed nonempty strings.
		if raw == "" {
			return nil, false
		}
		parsed, valid := ParseISO(strings.ReplaceAll(raw, "Z", "+00:00"))
		if !valid {
			return nil, true
		}
		at := parsed.Instant().UTC()
		if at.Year() < 1 || at.Year() > 9999 {
			return nil, true
		}
		date, ok = DateTime{Time: at, Aware: true}, true
	case int64:
		date, ok = epochDateTime(float64(raw))
	case int:
		date, ok = epochDateTime(float64(raw))
	case float64:
		date, ok = epochDateTime(raw)
	}
	if !ok {
		return nil, false
	}
	wire := wireUTC(date.Instant())
	return &wire, true
}
