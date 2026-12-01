package main

import (
	"encoding/json"
	"testing"
)

func TestSettledOutboxReceiptComparison(t *testing.T) {
	t.Parallel()
	const key = "sync_reprocess_outbox/receipt"
	tests := []struct {
		name  string
		field string
		py    map[string]any
		goRow map[string]any
		allow bool
	}{
		{"numeric clocks", "first_pending_at", map[string]any{"first_pending_at": json.Number("1")}, map[string]any{"first_pending_at": json.Number("2")}, true},
		{"missing clock", "task_due_at", nil, map[string]any{"task_due_at": json.Number("2")}, false},
		{"wrong clock type", "task_due_at", map[string]any{"task_due_at": "1"}, map[string]any{"task_due_at": json.Number("2")}, false},
		{"per-attempt owner", "owner", map[string]any{"owner": "00000000000040008000000000000001"}, map[string]any{"owner": "00000000000040008000000000000002"}, true},
		{"non-token owner", "owner", map[string]any{"owner": "user"}, map[string]any{"owner": "other-user"}, false},
		{"null reason", "deferred_reason", nil, map[string]any{"deferred_reason": nil}, true},
		{"active defer reason", "deferred_reason", nil, map[string]any{"deferred_reason": "summary_owner_changed"}, false},
		{"false park flag", "finalization_owner_parked", nil, map[string]any{"finalization_owner_parked": false}, true},
		{"true park flag", "finalization_owner_parked", nil, map[string]any{"finalization_owner_parked": true}, false},
		{"retained owner", "first_pending_at", map[string]any{"first_pending_at": json.Number("1")}, map[string]any{"first_pending_at": json.Number("2"), "uid": "owner"}, false},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			receipt := func(fields map[string]any) *observation {
				row := map[string]any{"dormant": true, "summary_seen": true}
				for name, value := range fields {
					row[name] = value
				}
				return &observation{Derived: map[string]any{key: row}}
			}
			python, goRun := receipt(tc.py), receipt(tc.goRow)
			diffs := []difference{}
			compareDerivedDocuments(&diffs, python, goRun)
			applyComparisonRules(diffs, python, goRun, nil, nil)
			path := "/derived_documents/" + escapePointer(key) + "/" + tc.field
			for _, diff := range diffs {
				if diff.Path == path {
					if (diff.Reason != "") != tc.allow {
						t.Fatalf("allow = %v, want %v: %+v", diff.Reason != "", tc.allow, diff)
					}
					return
				}
			}
			t.Fatalf("missing difference at %s: %+v", path, diffs)
		})
	}
}
