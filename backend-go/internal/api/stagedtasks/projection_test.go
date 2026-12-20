package stagedtasks

import (
	"slices"
	"testing"
	"time"
)

func TestProjectionUsesTerminalEvidenceAndCanonicalPrecedence(t *testing.T) {
	now := time.Unix(1000, 0).UTC()
	legacy := []Document{
		{"id": "hidden"},
		{"id": "collision", "description": "legacy"},
		{"id": "middle", "updated_at": now, "relevance_score": int64(2)},
		{"id": "recent", "created_at": now},
		{"id": "completed", "completed": true},
	}
	candidates := []Document{
		{"candidate_id": "collision", "status": "pending", "subject_kind": "task", "proposed_action": "create",
			"source_surface": "legacy_staged", "task_change": map[string]any{"description": "canonical"},
			"compatibility": map[string]any{"relevance_score": int64(1)}},
		{"candidate_id": "done", "status": "accepted", "subject_kind": "task", "proposed_action": "create",
			"evidence_refs": []any{map[string]any{"kind": "external", "id": "legacy-staged-hidden"}}},
	}
	rows := projection(legacy, candidates)
	var ids []string
	for _, row := range rows {
		ids = append(ids, text(row["id"]))
	}
	if !slices.Equal(ids, []string{"collision", "middle", "recent"}) {
		t.Fatalf("projected order = %v", ids)
	}
	if rows[0]["description"] != "canonical" || rows[1]["created_at"] != now {
		t.Fatalf("unexpected projected fields: %v", rows)
	}
}

func TestSuggestedSuppressesBySemanticIdentityAndExpiresOldRows(t *testing.T) {
	now := time.Unix(200000, 0).UTC()
	makeRow := func(id, description, status string, created time.Time) Document {
		return Document{
			"candidate_id": id, "subject_kind": "task", "proposed_action": "create", "status": status,
			"task_change":        map[string]any{"description": description, "owner": "unknown"},
			"capture_confidence": 0.9, "ownership_confidence": 0.9, "created_at": created,
			"evidence_refs": []any{map[string]any{"kind": "external", "id": "fixture"}},
		}
	}
	terminal := makeRow("terminal", "Older", "accepted", now.Add(-time.Hour))
	terminal["resolved_at"] = now
	rows := []Document{
		makeRow("first", "Ship", "pending", now),
		makeRow("duplicated", "[screen] SHIP", "pending", now),
		makeRow("muted", "Muted", "pending", now),
		makeRow("muted-duplicate", "muted", "pending", now),
		makeRow("resolved-duplicate", "older", "pending", now),
		terminal,
		makeRow("too-old", "Old", "pending", now.Add(-48*time.Hour)),
	}
	result := suggested(rows, map[string]bool{overrideKey("muted"): true}, now, 5)
	if len(result) != 1 || result[0]["candidate_id"] != "first" {
		t.Fatalf("suggestions = %v", result)
	}
}

func TestProjectionLegacyCompletionTruthiness(t *testing.T) {
	for _, value := range []any{true, int64(1), -1.5, "false", []byte{1}, []any{false}, map[string]any{"done": false}} {
		if rows := projection([]Document{{"id": "closed", "completed": value}}, nil); len(rows) != 0 {
			t.Errorf("completed=%#v exposed a closed row", value)
		}
	}
	for _, value := range []any{nil, false, int64(0), 0.0, "", []byte{}, []any{}, map[string]any{}} {
		if rows := projection([]Document{{"id": "open", "completed": value}}, nil); len(rows) != 1 {
			t.Errorf("completed=%#v hid an active row", value)
		}
	}
}
