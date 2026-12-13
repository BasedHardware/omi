package main

import "testing"

func TestAssignmentIndexPresenceRequiresPairedCheckpoint(t *testing.T) {
	const day = "2026-12-03"
	first, second := map[string]any{"id": "first"}, map[string]any{"id": "second"}
	checkpoint := func() map[string]any {
		return map[string]any{"recent": []any{first, second}, day: []any{first}}
	}
	for _, test := range []struct {
		name   string
		change func(*observation)
		clear  bool
	}{
		{"matched", func(*observation) {}, true},
		{"missing", func(run *observation) { run.AssignmentIndexCheckpoint = nil }, false},
		{"different order", func(run *observation) {
			run.AssignmentIndexCheckpoint["recent"] = []any{second, first}
		}, false},
		{"different day", func(run *observation) {
			delete(run.AssignmentIndexCheckpoint, day)
			run.AssignmentIndexCheckpoint["2026-12-04"] = []any{first}
		}, false},
		{"different entry", func(run *observation) {
			run.AssignmentIndexCheckpoint[day] = []any{second}
		}, false},
	} {
		t.Run(test.name, func(t *testing.T) {
			python, goRun := ruleRun(), ruleRun()
			python.AssignmentIndexCheckpoint, goRun.AssignmentIndexCheckpoint = checkpoint(), checkpoint()
			test.change(goRun)
			for _, key := range []string{"recent", day, "2026-12-04", "clock-anchor"} {
				goRun.Derived["users/u/sync_assignment/"+key] = map[string]any{"entries": []any{first}}
			}
			goRun.Derived["users/other/sync_assignment/recent"] = map[string]any{"entries": []any{first}}
			diffs := compareObservations(python, goRun)
			for _, doc := range []string{"users/u/sync_assignment/recent", "users/u/sync_assignment/" + day} {
				if hasUnexplainedAt(diffs, "/derived_documents/"+escapePointer(doc)) == test.clear {
					t.Fatalf("unexpected disposition for %s: %+v", doc, diffs)
				}
			}
			for _, doc := range []string{"users/u/sync_assignment/2026-12-04", "users/u/sync_assignment/clock-anchor", "users/other/sync_assignment/recent"} {
				if !hasUnexplainedAt(diffs, "/derived_documents/"+escapePointer(doc)) {
					t.Fatalf("unwitnessed document %s was explained: %+v", doc, diffs)
				}
			}
		})
	}
}

func TestAssignmentCheckpointDoesNotExplainFieldDifferencesOrInvalidShapes(t *testing.T) {
	python, goRun := ruleRun(), ruleRun()
	entries := []any{map[string]any{"id": "first"}}
	checkpoint := map[string]any{"recent": entries, "2026-12-03": entries}
	python.AssignmentIndexCheckpoint, goRun.AssignmentIndexCheckpoint = checkpoint, checkpoint
	const recent = "users/u/sync_assignment/recent"
	const day = "users/u/sync_assignment/2026-12-03"
	python.Derived[recent] = map[string]any{"entries": entries}
	goRun.Derived[recent] = map[string]any{"entries": []any{map[string]any{"id": "changed"}}}
	goRun.Derived[day] = map[string]any{"entries": entries, "unexpected": true}
	diffs := compareObservations(python, goRun)
	if !hasUnexplainedAt(diffs, "/derived_documents/"+escapePointer(recent)+"/entries/0/id") ||
		!hasUnexplainedAt(diffs, "/derived_documents/"+escapePointer(day)) {
		t.Fatalf("checkpoint hid a content or shape difference: %+v", diffs)
	}
}
