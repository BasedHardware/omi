package main

import (
	"strings"
	"time"
)

func reviewAssignmentIndexPresence(diffs []difference, python, goRun *observation) {
	pyCheckpoint, goCheckpoint := python.AssignmentIndexCheckpoint, goRun.AssignmentIndexCheckpoint
	if python.OwnerID == "" || python.OwnerID != goRun.OwnerID || !matchingAssignmentIndex(pyCheckpoint, goCheckpoint) {
		return
	}

	for i := range diffs {
		diff := &diffs[i]
		if diff.Reason != "" || (diff.Kind != "missing_in_python" && diff.Kind != "missing_in_go") {
			continue
		}
		pointer := pointerParts(diff.Path)
		if len(pointer) != 2 || pointer[0] != "derived_documents" {
			continue
		}
		path := strings.Split(pointer[1], "/")
		if len(path) != 4 || path[0] != "users" || path[1] != python.OwnerID || path[2] != "sync_assignment" {
			continue
		}
		if _, ok := pyCheckpoint[path[3]]; !ok {
			continue
		}
		present := goRun.Derived
		if diff.Kind == "missing_in_go" {
			present = python.Derived
		}
		doc, ok := present[pointer[1]].(map[string]any)
		if ok && len(doc) == 1 && validAssignmentEntries(doc["entries"]) {
			diff.Reason = "paired post-assignment indexes match exact document keys and ordered entries"
		}
	}
}

func matchingAssignmentIndex(python, goIndex map[string]any) bool {
	recent, ok := python["recent"].([]any)
	if !ok || len(recent) == 0 || len(python) < 2 || !equalReplayValue(python, goIndex) {
		return false
	}
	for key, entries := range python {
		if key != "recent" {
			if _, err := time.Parse(time.DateOnly, key); err != nil {
				return false
			}
		}
		if !validAssignmentEntries(entries) {
			return false
		}
	}
	return true
}

func validAssignmentEntries(value any) bool {
	entries, ok := value.([]any)
	if !ok || entries == nil {
		return false
	}
	for _, entry := range entries {
		id, ok := objectField(entry, "id").(string)
		if !ok || id == "" {
			return false
		}
	}
	return true
}
