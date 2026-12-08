package rules

import (
	"maps"
	"slices"
	"strconv"
	"time"
)

const assignmentByteBudget = 900 * 1024
const assignmentAbsorptionByteBudget = 800 * 1024

type assignmentLimit struct {
	canonicalFull  bool
	knownFull      []string
	absorptionFull bool
}

// assignment.py:1210-1490 replans before any write. Only previously uncovered
// speech moves to a size rollover. The supplied estimator measures protected
// storage, including processing-field invalidation by the conversation adapter.
func (s *assignSnapshot) planWithSize(t assignmentTarget) (AssignmentPlan, error) {
	var chosen AssignmentPlan
	var err error
	if s.Replacement != nil {
		chosen, err = s.planReplacement(t)
	} else {
		chosen, err = s.planStampedMerge(t)
	}
	for err == nil && !chosen.RepeatOnly {
		limit := s.planLimit(chosen)
		switch {
		case limit.canonicalFull && len(limit.knownFull) == 0 && !chosen.Created && len(chosen.Survivors) == 0 && len(chosen.Absorbed) == 0 && s.Replacement == nil:
			return s.oversizedReplay(chosen), nil
		case limit.canonicalFull || len(limit.knownFull) > 0:
			chosen, err = s.moveFromFull(t, chosen, limit)
		case limit.absorptionFull:
			return s.stopOversizedAbsorption(t, chosen)
		default:
			return chosen, nil
		}
		if len(chosen.Additional) > 0 {
			return chosen, err
		}
	}
	return chosen, err
}

func (s *assignSnapshot) planLimit(plan AssignmentPlan) assignmentLimit {
	limit := assignmentLimit{}
	primary := "conversations/" + plan.ConversationID
	for path, write := range plan.Changes {
		id, conversation := assignConversationPath(path)
		if !conversation {
			continue
		}
		if (path == primary || slices.Contains(plan.Absorbed, id)) && slices.Contains(s.FullIDs, id) {
			limit.knownFull = append(limit.knownFull, id)
		}
		if s.StoredBytes == nil {
			continue
		}
		size := s.StoredBytes(path, s.Rows[path], write)
		limit.canonicalFull = limit.canonicalFull || path == primary && size > assignmentByteBudget
		limit.absorptionFull = limit.absorptionFull || len(plan.Absorbed) > 0 && size > assignmentAbsorptionByteBudget
	}
	return limit
}

func assignConversationPath(path string) (string, bool) {
	const prefix = "conversations/"
	if len(path) > len(prefix) && path[:len(prefix)] == prefix {
		return path[len(prefix):], true
	}
	return "", false
}

func (s *assignSnapshot) oversizedReplay(chosen AssignmentPlan) AssignmentPlan {
	current := s.Rows["conversations/"+chosen.ConversationID]
	return AssignmentPlan{ConversationID: chosen.ConversationID, Conversation: current,
		Transcript: assignList(current["transcript_segments"]), Survivors: []AssignmentRow{}, Changes: map[string]AssignmentWrite{}, RepeatOnly: true}
}

func (s *assignSnapshot) moveFromFull(t assignmentTarget, chosen AssignmentPlan, limit assignmentLimit) (AssignmentPlan, error) {
	for _, id := range limit.knownFull {
		s.excluded[id] = true
	}
	if limit.canonicalFull {
		s.excluded[chosen.ConversationID] = true
	}
	selected := s.freshSpeech(chosen)
	s.Incoming["transcript_segments"] = selected
	s.Replacement = nil
	candidate, err := s.planMerge(t)
	if err == nil && s.availableRollover(candidate) {
		return candidate, nil
	}
	return s.freshSizePlans(selected)
}

func (s *assignSnapshot) availableRollover(candidate AssignmentPlan) bool {
	return !s.excluded[candidate.ConversationID] &&
		(!candidate.Created || s.conversation(candidate.ConversationID) == nil && len(candidate.Survivors) > 0)
}

func (s *assignSnapshot) freshSpeech(plan AssignmentPlan) []AssignmentRow {
	incoming := assignList(s.Incoming["transcript_segments"])
	if s.Replacement != nil {
		return incoming
	}
	kept := map[string]bool{}
	for _, segment := range plan.Survivors {
		kept[assignText(segment, "id")] = true
	}
	out := make([]AssignmentRow, 0, len(plan.Survivors))
	for _, segment := range incoming {
		if kept[assignText(segment, "id")] {
			out = append(out, segment)
		}
	}
	return out
}

func (s *assignSnapshot) stopOversizedAbsorption(t assignmentTarget, chosen AssignmentPlan) (AssignmentPlan, error) {
	for _, id := range []string{chosen.Absorbed[len(chosen.Absorbed)-1], chosen.ConversationID} {
		attempt := *s
		attempt.excluded = maps.Clone(s.excluded)
		attempt.excluded[id] = true
		candidate, err := attempt.planMerge(t)
		s.buckets = attempt.buckets
		if err == nil && attempt.availableRollover(candidate) {
			if limit := attempt.planLimit(candidate); !limit.canonicalFull && !limit.absorptionFull && len(limit.knownFull) == 0 {
				return candidate, nil
			}
		}
	}
	return s.freshSizePlans(assignList(s.Incoming["transcript_segments"]))
}

func (s *assignSnapshot) freshSizePlans(segments []AssignmentRow) (AssignmentPlan, error) {
	if s.UUIDv5URL == nil {
		return AssignmentPlan{}, AssignmentError("size_cap_rollover_unavailable")
	}
	anchor := assignText(s.Incoming, "id")
	first := 0
	if len(segments) > 0 {
		first = s.inputIndices[assignText(segments[0], "id")]
	}
	cid := s.rolloverID(anchor, first)
	isolated := *s
	isolated.Incoming = maps.Clone(s.Incoming)
	isolated.Incoming["id"], isolated.Incoming["transcript_segments"] = cid, segments
	isolated.isolated = true
	isolated.extentStart, isolated.extentEnd = assignSizeExtent(s.Incoming, segments)
	row := s.conversation(cid)
	if row != nil && (!assignAutoMergeable(row) || assignTruthy(row["deleted"])) {
		return AssignmentPlan{}, AssignmentError("provenance_mismatch")
	}
	t := assignmentTarget{anchorID: cid, anchor: row}
	plan, err := isolated.planMerge(t)
	s.buckets = isolated.buckets
	if err != nil || !isolated.planLimit(plan).canonicalFull {
		return plan, err
	}
	if len(segments) <= 1 {
		return AssignmentPlan{}, AssignmentError("size_cap_rollover_unavailable")
	}
	middle := len(segments) / 2
	left, err := s.freshSizePlans(segments[:middle])
	if err != nil {
		return AssignmentPlan{}, err
	}
	return s.appendSizePlan(left, segments[middle:])
}

func (s *assignSnapshot) appendSizePlan(left AssignmentPlan, segments []AssignmentRow) (AssignmentPlan, error) {
	rightSnapshot := *s
	rightSnapshot.indexPlanned = left.Changes
	right, err := rightSnapshot.freshSizePlans(segments)
	s.buckets = rightSnapshot.buckets
	if err != nil {
		return AssignmentPlan{}, err
	}
	maps.Copy(left.Changes, right.Changes)
	left.Survivors = append(left.Survivors, right.Survivors...)
	left.Additional = append(left.Additional, AssignmentOutput{ConversationID: right.ConversationID, Created: right.Created,
		Conversation: right.Conversation, Survivors: right.Survivors})
	left.Additional = append(left.Additional, right.Additional...)
	return left, nil
}

func (s *assignSnapshot) rolloverID(anchor string, first int) string {
	prefix := "sync-size-rollover:" + anchor + ":" + strconv.Itoa(first) + ":"
	for slot := 0; slot <= len(s.FullIDs); slot++ {
		if id := s.UUIDv5URL(prefix + strconv.Itoa(slot)); !slices.Contains(s.FullIDs, id) {
			return id
		}
	}
	return ""
}

func assignSizeExtent(incoming AssignmentRow, segments []AssignmentRow) (time.Time, time.Time) {
	origin := assignTime(incoming, "started_at")
	start, end := assignTime(incoming, "finished_at"), origin
	if len(segments) == 0 {
		return origin, start
	}
	for _, segment := range segments {
		start = assignEarlier(start, assignAdd(origin, assignNumber(segment, "start")))
		end = assignLater(end, assignAdd(origin, assignNumber(segment, "end")))
	}
	return start, end
}
