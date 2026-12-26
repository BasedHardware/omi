package stagedtasks

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"slices"
	"strings"
	"time"
)

func confidence(value any) float64 {
	switch number := value.(type) {
	case float64:
		return number
	case int64:
		return float64(number)
	default:
		return 0
	}
}

func suggestionShape(row Document) bool {
	if row["proposed_action"] != "create" || confidence(row["capture_confidence"]) < 0.8 {
		return false
	}
	evidence, ok := row["evidence_refs"].([]any)
	if !ok || len(evidence) == 0 {
		return false
	}
	if confidence(row["ownership_confidence"]) < 0.8 && nested(row["reminder_origin"])["review_reason"] != "owner_unresolved" {
		return false
	}
	switch row["subject_kind"] {
	case "task":
		return nested(row["task_change"]) != nil
	case "workstream":
		return nested(row["workstream_proposal"]) != nil
	default:
		return false
	}
}

func normalized(value any) string {
	label := strings.TrimSpace(text(value))
	label = strings.TrimPrefix(label, "[screen] ")
	label = strings.TrimSuffix(label, " [screen]")
	return strings.ToLower(strings.TrimSpace(label))
}

type taskIdentity struct {
	Description, Owner, Due, Recurrence, Parent, Goal, Workstream string
}

func taskKey(task map[string]any, row Document) taskIdentity {
	due := timestamp(task["due_at"], time.Time{})
	var instant string
	if !due.IsZero() {
		instant = due.Format(time.RFC3339Nano)
	}
	return taskIdentity{normalized(task["description"]), text(task["owner"]), instant, text(task["recurrence_rule"]),
		text(task["recurrence_parent_id"]), text(row["goal_id"]), text(row["workstream_id"])}
}

func suggestionIdentity(row Document) string {
	var identity any
	switch row["subject_kind"] {
	case "task":
		task := nested(row["task_change"])
		key := taskKey(task, row)
		identity = key
		if row["reminder_origin"] != nil {
			identity = [3]any{key, ConversationEvidence(row), reminderPrecision(task)}
		}
	case "workstream":
		proposal := nested(row["workstream_proposal"])
		identity = struct {
			Title, Objective string
			Anchor           taskIdentity
		}{normalized(proposal["title"]), normalized(proposal["objective"]), taskKey(nested(proposal["anchor_task"]), row)}
	}
	encoded, err := json.Marshal(identity)
	if err != nil {
		return "id:" + text(row["candidate_id"])
	}
	return string(encoded)
}

// ConversationEvidence lists the conversations a Candidate cites, in ID order.
func ConversationEvidence(row Document) []string {
	var ids []string
	if evidence, ok := row["evidence_refs"].([]any); ok {
		for _, value := range evidence {
			ref := nested(value)
			if ref["kind"] == "conversation" {
				ids = append(ids, text(ref["id"]))
			}
		}
	}
	slices.Sort(ids)
	return ids
}

func reminderPrecision(task map[string]any) any {
	due := nested(task["due"])
	if due == nil {
		return nil
	}
	var expression string
	if due["kind"] == "unresolved" {
		expression = text(due["expression"])
	}
	return [4]string{text(due["kind"]), text(due["date"]), text(due["timezone"]), expression}
}

func overrideKey(id string) string {
	digest := sha256.Sum256([]byte(id))
	return "candidate_" + hex.EncodeToString(digest[:16])
}

type suggestion struct {
	row Document
	key string
}

// OpenSuggestion reports whether a Candidate still waits for a decision inside its window.
func OpenSuggestion(row Document, now time.Time) bool {
	created := timestamp(row["created_at"], time.Time{})
	return row["status"] == "pending" && now.Before(timestamp(row["expires_at"], created.Add(48*time.Hour)))
}

func suggested(rows []Document, overrides map[string]bool, now time.Time, limit int) []Document {
	closed := make(map[string]time.Time)
	suppressed := make(map[string]bool)
	var eligible []suggestion
	for _, row := range rows {
		if !suggestionShape(row) {
			continue
		}
		key := suggestionIdentity(row)
		muted := overrides[overrideKey(text(row["candidate_id"]))]
		suppressed[key] = suppressed[key] || muted
		switch row["status"] {
		case "pending":
			if OpenSuggestion(row, now) {
				eligible = append(eligible, suggestion{row: row, key: key})
			}
		case "accepted", "rejected":
			resolved := timestamp(row["resolved_at"], time.Time{})
			if resolved.After(closed[key]) {
				closed[key] = resolved
			}
		}
	}
	result := make([]Document, 0, min(limit, 5))
	for _, candidate := range eligible {
		if suppressed[candidate.key] || !timestamp(candidate.row["created_at"], time.Time{}).After(closed[candidate.key]) {
			continue
		}
		result = append(result, candidate.row)
		if len(result) == min(limit, 5) {
			break
		}
		suppressed[candidate.key] = true
	}
	return result
}
