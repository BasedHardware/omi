package rules

import (
	"cmp"
	"maps"
	"slices"
	"time"
)

const assignRecent = "sync_assignment/recent"

func assignDays(start, end time.Time, padding time.Duration) []string {
	if start.IsZero() || end.IsZero() {
		return nil
	}
	day := start.Add(-padding).UTC().Truncate(24 * time.Hour)
	last := end.Add(padding).UTC().Truncate(24 * time.Hour)
	var days []string
	for ; !day.After(last); day = day.AddDate(0, 0, 1) {
		days = append(days, "sync_assignment/"+day.Format(time.DateOnly))
	}
	return days
}

// assignment_index.py:24-53 maintains the migration fence and ordered UTC
// day documents, including padded buckets read during interval expansion.
func (s *assignSnapshot) indexEntries(start, end time.Time) map[string]AssignmentRow {
	recent := s.document(assignRecent)
	for _, day := range assignDays(start, end, assignmentGap) {
		if !slices.Contains(s.buckets, day) {
			s.buckets = append(s.buckets, day)
		}
	}
	result := map[string]AssignmentRow{}
	for _, row := range assignList(recent["entries"]) {
		result[assignText(row, "id")] = row
	}
	for _, day := range s.buckets {
		for _, row := range assignList(s.document(day)["entries"]) {
			result[assignText(row, "id")] = row
		}
	}
	return result
}

func (s *assignSnapshot) writeIndex(out *AssignmentPlan, result AssignmentRow, matched map[string]AssignmentRow) {
	entry := AssignmentRow{}
	for _, key := range []string{"id", "started_at", "finished_at", "source", "client_device_id", "is_locked"} {
		entry[key] = result[key]
	}
	if assignTruthy(result["sync_clock_run"]) {
		entry["sync_clock_run"] = result["sync_clock_run"]
	}
	if assignText(result, "capture_time_trust") == "untrusted" {
		entry["capture_time_trust"] = "untrusted"
	}
	replaced := maps.Clone(matched)
	replaced[assignText(result, "id")] = result
	occupied := assignDays(assignTime(result, "started_at"), assignTime(result, "finished_at"), 0)
	for _, day := range s.buckets {
		rows := assignIndexKeep(s.plannedIndex(out, day), replaced)
		if slices.Contains(occupied, day) {
			rows = append(rows, entry)
		}
		slices.SortStableFunc(rows, func(a, b AssignmentRow) int { return cmp.Compare(assignText(a, "id"), assignText(b, "id")) })
		out.Changes[day] = AssignmentWrite{"set", AssignmentRow{"entries": rows}}
	}
	rows := append(assignIndexKeep(s.plannedIndex(out, assignRecent), replaced), entry)
	out.Changes[assignRecent] = AssignmentWrite{"set", AssignmentRow{"entries": rows[max(0, len(rows)-128):]}}
}

func (s *assignSnapshot) plannedIndex(out *AssignmentPlan, path string) []AssignmentRow {
	row := s.Rows[path]
	if write, ok := s.indexPlanned[path]; ok {
		row = write.Fields
	}
	if write, ok := out.Changes[path]; ok {
		row = write.Fields
	}
	return assignList(row["entries"])
}

func assignIndexKeep(rows []AssignmentRow, replaced map[string]AssignmentRow) []AssignmentRow {
	kept := make([]AssignmentRow, 0, len(rows))
	for _, row := range rows {
		if replaced[assignText(row, "id")] == nil {
			kept = append(kept, row)
		}
	}
	return kept
}
