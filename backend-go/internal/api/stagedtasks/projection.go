package stagedtasks

import (
	"cmp"
	"slices"
	"strings"
	"time"
)

func text(value any) string {
	if valueText, ok := value.(string); ok {
		return valueText
	}
	return ""
}

func nested(value any) map[string]any {
	if object, ok := value.(map[string]any); ok {
		return object
	}
	return nil
}

func timestamp(value any, fallback time.Time) time.Time {
	if date, ok := value.(time.Time); ok {
		return date.UTC()
	}
	return fallback
}

func stagedRow(row Document, id string, created, updated time.Time) Document {
	description := text(row["description"])
	if description == "" {
		description = "Suggested task"
	}
	return Document{
		"id": id, "description": description, "completed": false,
		"created_at": created, "updated_at": updated, "due_at": row["due_at"],
		"source": row["source"], "priority": row["priority"], "metadata": row["metadata"],
		"category": row["category"], "relevance_score": row["relevance_score"],
	}
}

func candidateRow(candidate Document) Document {
	task := nested(candidate["task_change"])
	meta := nested(candidate["compatibility"])
	created := timestamp(candidate["created_at"], time.Unix(0, 0).UTC())
	updated := timestamp(candidate["resolved_at"], created)
	return stagedRow(Document{
		"description": task["description"], "due_at": task["due_at"], "priority": task["priority"],
		"source": candidate["source_surface"], "metadata": meta["metadata"],
		"category": meta["category"], "relevance_score": meta["relevance_score"],
	}, text(candidate["candidate_id"]), created, updated)
}

// LegacyIDs lists the historical rows a Candidate stands for.
func LegacyIDs(candidate Document) []string {
	refs, ok := candidate["evidence_refs"].([]any)
	if !ok {
		return nil
	}
	var ids []string
	for _, raw := range refs {
		ref := nested(raw)
		id, marked := strings.CutPrefix(text(ref["id"]), "legacy-staged-")
		if marked && text(ref["kind"]) == "external" {
			ids = append(ids, id)
		}
	}
	return ids
}

// Legacy Firestore rows predate the boolean schema. Python tests the
// truthiness of completed, including nonempty strings such as "false".
func legacyCompleted(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case int64:
		return v != 0
	case float64:
		return v != 0
	case string:
		return v != ""
	case []byte:
		return len(v) != 0
	case []any:
		return len(v) != 0
	case map[string]any:
		return len(v) != 0
	default:
		return true
	}
}

// Compatible reports whether the staged-task list shows a pending Candidate in place of historical rows.
func Compatible(candidate Document) bool {
	return candidate["subject_kind"] == "task" && candidate["proposed_action"] == "create" &&
		(candidate["source_surface"] == "legacy_staged" || len(LegacyIDs(candidate)) > 0)
}

func projection(legacy, candidates []Document) []Document {
	represented := make(map[string]bool)
	rows := make(map[string]Document)
	for _, candidate := range candidates {
		if !Compatible(candidate) {
			continue
		}
		for _, id := range LegacyIDs(candidate) {
			represented[id] = true
		}
		if candidate["status"] == "pending" {
			rows[text(candidate["candidate_id"])] = candidateRow(candidate)
		}
	}
	for _, row := range legacy {
		id := text(row["id"])
		if id == "" || represented[id] || rows[id] != nil || legacyCompleted(row["completed"]) {
			continue
		}
		created := timestamp(row["created_at"], timestamp(row["updated_at"], time.Unix(0, 0).UTC()))
		rows[id] = stagedRow(row, id, created, timestamp(row["updated_at"], created))
	}
	items := make([]Document, 0, len(rows))
	for _, row := range rows {
		items = append(items, row)
	}
	slices.SortFunc(items, compareRows)
	return items
}

func compareRows(a, b Document) int {
	x, scoredX := a["relevance_score"].(int64)
	y, scoredY := b["relevance_score"].(int64)
	if scoredX != scoredY {
		if scoredX {
			return -1
		}
		return 1
	}
	return cmp.Or(cmp.Compare(x, y), timestamp(b["created_at"], time.Time{}).Compare(timestamp(a["created_at"], time.Time{})),
		cmp.Compare(text(a["id"]), text(b["id"])))
}
