package rules

import "time"

// recorded_time.py:21-55 and :117-158 keep wall-clock processing time out
// of recorded extents, while preserving a proved sync tail.
func assignPlaced(segment AssignmentRow) bool {
	start, end := assignNumber(segment, "start"), assignNumber(segment, "end")
	return assignNumeric(segment, "start") && assignNumeric(segment, "end") &&
		assignFinite(start) && assignFinite(end) && start < end &&
		assignText(segment, "audio_alignment") != "unplaced"
}

func assignRecordedSpan(row AssignmentRow) (time.Time, time.Time) {
	origin := assignTime(row, "started_at")
	if origin.IsZero() {
		return time.Time{}, time.Time{}
	}
	var start, end time.Time
	for _, segment := range assignList(row["transcript_segments"]) {
		if assignPlaced(segment) {
			start = assignEarlier(start, assignAdd(origin, assignNumber(segment, "start")))
			end = assignLater(end, assignAdd(origin, assignNumber(segment, "end")))
		}
	}
	return start, end
}

func assignRecordedEnd(row AssignmentRow, fallback time.Time) time.Time {
	end := assignTime(row, "sync_recorded_end_at")
	if end.IsZero() && assignTruthy(row["sync_content_revision"]) && !assignTruthy(row["sync_live_target"]) {
		end = assignTime(row, "finished_at")
	}
	return assignFirstTime(end, fallback)
}

func assignConversationSpan(row AssignmentRow) (time.Time, time.Time) {
	start, end := assignTime(row, "recorded_start"), assignTime(row, "recorded_end")
	if !start.IsZero() && !end.IsZero() && !end.Before(start) {
		return start, end
	}
	if row["recorded_start"] != nil || row["recorded_end"] != nil {
		return time.Time{}, time.Time{}
	}
	origin := assignTime(row, "started_at")
	if origin.IsZero() {
		return origin, origin
	}
	start, end = assignRecordedSpan(row)
	end = assignLater(assignRecordedEnd(row, end), assignTime(row, "last_speech_at"))
	live := assignAny(row, "sync_live_target", "audio_timeline") ||
		assignText(assignObject(row["capture_evidence"]), "origin") == "live" ||
		assignText(row, "status") == "in_progress"
	if end.IsZero() && !live && len(assignList(row["transcript_segments"])) == 0 {
		end = assignTime(row, "finished_at")
	}
	start = assignFirstTime(start, origin)
	return start, assignLater(start, end)
}

func assignWriteSpan(row, incoming AssignmentRow) {
	delete(row, "recorded_start")
	delete(row, "recorded_end")
	start, end := assignConversationSpan(row)
	row["recorded_start"], row["recorded_end"] = assignNullableTime(start), assignNullableTime(end)
	row["arrival_at"] = assignNullableTime(assignFirstTime(assignTime(row, "arrival_at"), assignTime(incoming, "arrival_at")))
	switch {
	case assignText(row, "capture_time_trust") == "untrusted":
		row["clock"] = "imported"
	case assignTruthy(row["audio_timeline"]):
		row["clock"] = "frame"
	case assignTruthy(row["sync_clock_run"]):
		row["clock"] = "estimated_device"
	default:
		row["clock"] = "device"
	}
}

// triggers.py:40-55, :86-98 and assignment.py:1128-1134 admit a new v3
// row before matching and stamp landing only for the winning recording.
func assignMarkV3(row AssignmentRow, now time.Time) {
	source := assignText(row, "source")
	if (source == "omi" || source == "phone") && !assignAny(row, "imported", "v3_derived") &&
		assignText(row, "data_protection_level") != "private" {
		row["recording"], row["terminal_no_derived_effects"], row["v3_pending"] = true, true, true
		row["v3_pending_since"], row["v3_speech_landed_at"] = now, now
		row["structured"] = AssignmentRow{}
	}
}
