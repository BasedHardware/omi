package rules

import (
	"maps"
	"time"
)

// assignment.py:1284-1354 does not let a fallback stamp widen the recording
// by more than five minutes. Proven interval bindings use the ordinary plan.
func (s *assignSnapshot) planStampedMerge(t assignmentTarget) (AssignmentPlan, error) {
	plan, err := s.planMerge(t)
	if err != nil || s.LineageBinding != "stamp_fallback" || t.id == "" || !assignTruthy(plan.Conversation["sync_live_target"]) {
		return plan, err
	}
	growth := assignRowLength(plan.Conversation) - assignRowLength(t.row)
	if growth <= 300*time.Second {
		return plan, nil
	}
	if len(plan.Survivors) == 0 {
		row := t.row
		if t.anchor != nil {
			row = t.anchor
		}
		plan.ConversationID, plan.Conversation = assignText(row, "id"), row
		plan.Transcript = assignList(row["transcript_segments"])
		plan.Changes, plan.Absorbed, plan.RepeatOnly = map[string]AssignmentWrite{}, nil, true
		return plan, nil
	}
	if s.RediscoverOnReroute {
		return AssignmentPlan{}, AssignmentError("discovery_required")
	}
	s.excluded[t.id] = true
	t.id, t.hint, t.row = "", "", nil
	s.Incoming["transcript_segments"] = s.freshSpeech(plan)
	for _, cid := range s.LiveCandidateIDs {
		s.conversation(cid)
	}
	return s.planMerge(t)
}

func assignRowLength(row AssignmentRow) time.Duration {
	return assignTime(row, "finished_at").Sub(assignTime(row, "started_at"))
}

// assignment.py:1083-1108 uses discovery hints only for a bounded hold on
// visibility. They cannot transfer the transcript or extend a prior hold.
func (s *assignSnapshot) assignBridgeHold(row AssignmentRow) {
	if assignTruthy(row["sync_live_target"]) {
		delete(row, "sync_bridge_pending")
		return
	}
	if _, exists := row["sync_bridge_pending"]; exists || !s.Policy.LiveOverlap || assignCurated(row) ||
		assignAlreadyProcessed(row) || assignText(row, "status") != "completed" {
		return
	}
	var target string
	for _, cid := range s.LiveCandidateIDs {
		raw := s.conversation(cid)
		if raw != nil && !s.tombstone(cid) && assignBridgeHint(raw, s.Incoming, s.Policy.CaptureCoverage) &&
			(target == "" || cid < target) {
			target = cid
		}
	}
	if target != "" {
		row["sync_bridge_pending"] = AssignmentRow{"target_id": target, "expires_at": assignmentTimestamp(s.Now) + 600}
	}
}

func assignBridgeHint(raw, incoming AssignmentRow, coverage bool) bool {
	status := assignText(raw, "status")
	if status != "in_progress" && status != "processing" || assignAny(raw, "v3_derived", "deleted", "sync_merged_into") ||
		!assignSameDomain(raw, incoming) || !assignSamePartition(raw, incoming, coverage) {
		return false
	}
	left := assignLater(assignTime(raw, "started_at"), assignTime(incoming, "started_at"))
	right := minTime(assignTime(raw, "finished_at"), assignTime(incoming, "finished_at"))
	return left.Before(right)
}

// processing_hold.py:147-181 resets the offset only when this input owns the
// new end. A retry preserves the original pending clock.
func (s *assignSnapshot) assignProcessingHold(row AssignmentRow, recordedInputFinish time.Time) {
	if !s.Policy.ProcessingHold {
		return
	}
	const key = "sync_processing_hold"
	state := maps.Clone(assignObject(row[key]))
	if state == nil {
		state = AssignmentRow{}
	}
	finish := assignTime(row, "finished_at")
	if !recordedInputFinish.Before(finish) {
		if s.CaptureClockOffset > 0 {
			state["content_clock_offset"], state["content_clock_end"] = s.CaptureClockOffset, assignmentTimestamp(finish)
		} else {
			delete(state, "content_clock_offset")
			delete(state, "content_clock_end")
		}
	}
	now := assignmentTimestamp(s.Now)
	if !assignTruthy(state["pending_since"]) {
		state["pending_since"] = now
	}
	state["held"], state["last_content_at"] = true, max(assignNumber(state, "last_content_at"), now)
	row[key] = state
}
