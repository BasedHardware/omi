package main

import (
	"encoding/json"
	"maps"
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
				maps.Copy(row, fields)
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

const summaryReceiptKey = "sync_reprocess_outbox/receipt"

func settledSummaryReceiptPair() (map[string]any, map[string]any) {
	const owner = "00000000000040008000000000000001"
	python := map[string]any{
		"dormant": true, "summary_seen": true, "version": json.Number("4"),
		"lease_until": json.Number("0"), "owner": owner, "summary_seen_by": owner,
	}
	goRow := maps.Clone(python)
	goRow["lease_until"], goRow["summary_seen_by"] = json.Number("0.0"), nil
	return python, goRow
}

func checkSummarySeenByDifference(t *testing.T, diffs []difference, prefix string, allowed bool) {
	t.Helper()
	path := prefix + "/derived_documents/" + escapePointer(summaryReceiptKey) + "/summary_seen_by"
	for _, diff := range diffs {
		if diff.Path == path {
			if (diff.Reason != "") != allowed {
				t.Fatalf("reviewed = %v, want %v: %+v", diff.Reason != "", allowed, diff)
			}
			return
		}
	}
	t.Fatalf("missing summary_seen_by difference at %s: %+v", path, diffs)
}

func TestClearedSummarySeenByRequiresSettledInactiveSameVersion(t *testing.T) {
	t.Parallel()
	for _, test := range []struct {
		name   string
		change func(map[string]any, map[string]any)
	}{
		{"approved", nil},
		{"different version", func(_, goRow map[string]any) { goRow["version"] = json.Number("5") }},
		{"versions absent", func(py, goRow map[string]any) {
			delete(py, "version")
			delete(goRow, "version")
		}},
		{"leased", func(py, _ map[string]any) { py["lease_until"] = json.Number("123.5") }},
		{"missing lease proof", func(_, goRow map[string]any) { delete(goRow, "lease_until") }},
		{"active", func(_, goRow map[string]any) { goRow["dormant"] = false }},
		{"unsettled", func(py, _ map[string]any) { py["summary_seen"] = false }},
		{"dispatch present", func(_, goRow map[string]any) { goRow["dispatch"] = map[string]any{} }},
		{"conversation present", func(_, goRow map[string]any) { goRow["conversation_id"] = "fixture" }},
		{"foreign marker", func(py, _ map[string]any) { py["summary_seen_by"] = "00000000000040008000000000000002" }},
		{"non UUID owner", func(py, _ map[string]any) { py["owner"], py["summary_seen_by"] = "other", "other" }},
		{"Go marker absent", func(_, goRow map[string]any) { delete(goRow, "summary_seen_by") }},
		{"Python marker absent S157", func(py, _ map[string]any) { delete(py, "summary_seen_by") }},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()
			pyRow, goRow := settledSummaryReceiptPair()
			if test.change != nil {
				test.change(pyRow, goRow)
			}
			py := &observation{Derived: map[string]any{summaryReceiptKey: pyRow}}
			goRun := &observation{Derived: map[string]any{summaryReceiptKey: goRow}}
			checkSummarySeenByDifference(t, compareObservations(py, goRun), "", test.change == nil)
		})
	}
}

func TestClearedSummarySeenByBeforeErasureRequiresReceiptRemoval(t *testing.T) {
	t.Parallel()
	for _, test := range []struct {
		name          string
		pythonRetains bool
		goRetains     bool
		noGoFinalView bool
	}{
		{name: "both removed"},
		{name: "Python retains", pythonRetains: true},
		{name: "Go retains", goRetains: true},
		{name: "both retain identical receipts", pythonRetains: true, goRetains: true},
		{name: "Go final view unavailable", noGoFinalView: true},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()
			py, goRun, _ := pairedErasureRuns(t)
			pyRow, goRow := settledSummaryReceiptPair()
			py.BeforeErasure.Derived[summaryReceiptKey] = pyRow
			goRun.BeforeErasure.Derived[summaryReceiptKey] = goRow
			if test.pythonRetains {
				py.Derived[summaryReceiptKey] = goRow
			}
			if test.goRetains {
				goRun.Derived[summaryReceiptKey] = goRow
			}
			if test.noGoFinalView {
				goRun.Derived = nil
			}
			allowed := !test.pythonRetains && !test.goRetains && !test.noGoFinalView
			checkSummarySeenByDifference(t, compareObservations(py, goRun), "/before_erasure", allowed)
		})
	}
}
