package reviewstore

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestJournalDiffUsesBoundedTypedVariants(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name  string
		row   map[string]any
		old   string
		next  string
		left  string
		right string
		field string
		hits  int
	}{
		{name: "legacy without text", row: map[string]any{"change": map[string]any{"kind": "other"}}},
		{name: "merge reference order", row: map[string]any{
			"change": map[string]any{"kind": "merge_memories", "refs": []any{
				map[string]any{"label": "  B \t team  "}, map[string]any{"label": "A team"},
			}},
		}, field: "merge", old: "B team + A team", next: "B \t team", hits: 2},
		{name: "memory hygiene preserves encrypted order", row: map[string]any{
			"change": map[string]any{"edit_kind": "retire_memory"},
			"memory_hygiene": journalJSON(t, `{"before":{"z":{"content":"first"},"a":{"content":"second"}},
				"after":{"z":{"content":"third"},"a":{"content":"last"}}}`),
		}, field: "content", old: "first", next: "last", hits: 1},
		{name: "generic owned field", row: map[string]any{
			"change": map[string]any{"kind": "title_conversation"},
			"edits": journalJSON(t, `[{"before":{"structured.title":{"present":false,"value":"private"}},
				"after":{"structured.title":{"present":true,"value":"Public title"}}}]`),
		}, field: "title", next: "Public title", hits: 1},
		{name: "bounded transcript with active corrections", row: map[string]any{
			"change": map[string]any{"kind": "other"},
			"transcript_overlay": map[string]any{"corrections": []any{
				map[string]any{"kind": "transcript", "before": strings.Repeat("é", 130) + "a!", "after": strings.Repeat("é", 130) + "b!"},
				map[string]any{"kind": "transcript", "before": "cat", "after": "dog"},
				map[string]any{"kind": "transcript", "before": "red", "after": "blue", "undone": true},
			}},
		}, field: "transcript", old: "a", next: "b", left: strings.Repeat("é", 120), right: "!", hits: 2},
		{name: "spelling selects main speech with Python word boundaries", row: map[string]any{
			"change": journalJSON(t, `{"edit_kind":"spelling","before":"é","after":"e",
				"context":{"main_index":1,"segments":[{"text":"é! a_é"},{"text":"[é] ٤é; é"}]}}`),
		}, field: "transcript", old: "é", next: "e", left: "[", right: "] ٤é; é", hits: 3},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := extractChangeDiff(tc.row, asObject(tc.row["change"]))
			if tc.field == "" {
				if got != nil {
					t.Fatalf("no diff expected, got %+v", got)
				}
				return
			}
			if got == nil || got.Occurrences == nil || *got.Occurrences != tc.hits ||
				diffString(got.Field) != tc.field || diffString(got.Before) != tc.old || diffString(got.After) != tc.next ||
				diffString(got.ContextBefore) != tc.left || diffString(got.ContextAfter) != tc.right {
				body, err := json.Marshal(got)
				t.Fatalf("diff = %s (marshal error %v)", body, err)
			}
		})
	}
}

func journalJSON(t *testing.T, raw string) any {
	t.Helper()
	decoder := json.NewDecoder(strings.NewReader(raw))
	decoder.UseNumber()
	value, err := decodeJournalJSON(decoder)
	if err != nil {
		t.Fatal(err)
	}
	return value
}

func diffString(value *string) string {
	if value == nil {
		return ""
	}
	return *value
}

func TestDreamJournalAudience(t *testing.T) {
	t.Parallel()
	audience := DreamAudience{Mode: "paid", PaidPercent: 100,
		Allowlisted: func(uid string) bool { return uid == "test-listed" },
		PaidPlan:    func(plan string) bool { return plan == "architect" },
	}
	for _, tc := range []struct {
		name string
		uid  string
		user map[string]any
		want bool
	}{
		{"paid", "test-paid", map[string]any{"subscription": map[string]any{"plan": "architect"}}, true},
		{"top level legacy", "test-paid", map[string]any{"plan": "architect"}, true},
		{"subscription precedence", "test-paid", map[string]any{"plan": "architect", "subscription": map[string]any{"plan": "basic"}}, false},
		{"listed", "test-listed", nil, true},
		{"canary", "dream-canary-test", map[string]any{"plan": "architect"}, false},
		{"deleting", "test-listed", map[string]any{"deletion_requested_at": "a synthetic timestamp"}, false},
		{"unpaid", "test-basic", nil, false},
	} {
		if got := audience.eligible(tc.uid, tc.user); got != tc.want {
			t.Errorf("%s: eligible = %v, want %v", tc.name, got, tc.want)
		}
	}
}

func TestOrderedFieldsTruthUsesValues(t *testing.T) {
	t.Parallel()
	if truthy(orderedFields{}) || !truthy(orderedFields{values: map[string]any{"x": nil}}) {
		t.Fatal("ordered fields should be truthy exactly when values are present")
	}
}
