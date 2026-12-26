package rules

import (
	"cmp"
	"maps"
	"slices"
	"time"
)

const assignmentGap = 120 * time.Second

type assignSnapshot struct {
	inputIndices map[string]int
	AssignmentInput
	excluded               map[string]bool
	reads                  map[string]bool
	buckets                []string
	isolated               bool
	extentStart, extentEnd time.Time
	indexPlanned           map[string]AssignmentWrite
	custodyAnchor          string
}

func (s *assignSnapshot) document(path string) AssignmentRow {
	s.reads[path] = true
	return s.Rows[path]
}

func (s *assignSnapshot) conversation(id string) AssignmentRow {
	if id == "" {
		return nil
	}
	return s.document("conversations/" + id)
}

func (s *assignSnapshot) tombstone(id string) bool {
	return id != "" && s.document("deleted_conversations/"+id) != nil
}

// assignment.py:304-375 checks retry lineage before any hints are trusted.
func (s *assignSnapshot) anchor(id string) (string, AssignmentRow, error) {
	seen := map[string]bool{}
	row := s.conversation(id)
	hasSmartState := false
	for {
		if s.tombstone(id) {
			return "", nil, AssignmentError("source_deleted")
		}
		next := assignText(row, "sync_merged_into")
		if next == "" {
			break
		}
		if seen[id] {
			return "", nil, AssignmentError("redirect_cycle")
		}
		seen[id] = true
		hasSmartState = hasSmartState || assignSmartLineage(row)
		id, row = next, s.conversation(next)
		hasSmartState = hasSmartState || assignSmartLineage(row)
		if s.Policy.Flatten && hasSmartState && (len(seen) > 1 || assignText(row, "sync_merged_into") != "" && !seen[id]) {
			return "", nil, AssignmentError("redirect_chain_too_long")
		}
	}
	if err := assignAnchorTerminus(row, len(seen) > 0, s.Policy.Flatten && hasSmartState, s.Policy.Flatten); err != nil {
		return "", nil, err
	}
	return id, row, nil
}

func assignAnchorTerminus(row AssignmentRow, redirected, smartRedirect, flatten bool) error {
	deleted := assignTruthy(row["deleted"])
	if flatten && !redirected && deleted && assignText(assignObject(row["smart_merge"]), "role") == "donor" {
		return AssignmentError("donor_tombstone_no_redirect")
	}
	if deleted || redirected && (row == nil || smartRedirect && assignTruthy(row["discarded"])) {
		return AssignmentError("source_deleted")
	}
	return nil
}

type assignmentTarget struct {
	anchorID, id, hint string
	anchor, row        AssignmentRow
}

func (s *assignSnapshot) target() (assignmentTarget, error) {
	ownID, own, err := s.anchor(assignText(s.Incoming, "id"))
	if err != nil {
		return assignmentTarget{}, err
	}
	t := assignmentTarget{anchorID: ownID, anchor: own, id: s.TargetID, row: s.conversation(s.TargetID)}
	if s.tombstone(t.id) {
		return t, AssignmentError("source_deleted")
	}
	if s.Policy.RequireLiveTarget && t.id != "" && t.row == nil {
		return t, AssignmentError("live_target_not_persisted")
	}
	if s.Policy.RedriveTarget {
		if lifecycleErr := assignRecordLifecycle(t.row, s.Replacement != nil); lifecycleErr != nil {
			return t, lifecycleErr
		}
	}
	if s.Replacement != nil {
		return t, nil
	}
	redirected, redirectErr := s.redirectTarget(&t)
	if redirectErr != nil {
		return t, redirectErr
	}
	err = s.selectTarget(&t, redirected)
	return t, err
}

func (s *assignSnapshot) selectTarget(t *assignmentTarget, redirected bool) error {
	if t.id == "" && s.Policy.LiveOverlap {
		t.id, t.row = s.chooseLive()
	}
	t.hint = t.id
	if t.id != "" && t.anchorID != t.id && assignTruthy(t.anchor["manual_speaker_assignments"]) {
		return AssignmentError("superseded")
	}
	if redirected && !assignSamePartition(t.row, s.Incoming, s.Policy.CaptureCoverage) {
		return AssignmentError("provenance_mismatch")
	}
	if !assignTargetUsable(t.row, s.Incoming, s.Policy) {
		t.id, t.row = "", nil
		if err := s.rerouteTarget(t.hint); err != nil {
			return err
		}
	}
	if t.anchor != nil && !assignSamePartition(t.anchor, s.Incoming, s.Policy.CaptureCoverage) {
		return AssignmentError("provenance_mismatch")
	}
	return nil
}

func (s *assignSnapshot) rerouteTarget(hint string) error {
	if hint == "" || !s.LineageEligible || !s.Policy.LineageResolve {
		return nil
	}
	if s.RediscoverOnReroute {
		return AssignmentError("discovery_required")
	}
	for _, cid := range s.LiveCandidateIDs {
		s.conversation(cid)
	}
	return nil
}

func assignSmartLineage(row AssignmentRow) bool {
	role := assignText(assignObject(row["smart_merge"]), "role")
	return role == "donor" || role == "survivor"
}

func (s *assignSnapshot) redirectTarget(t *assignmentTarget) (bool, error) {
	next := assignText(t.row, "sync_merged_into")
	if s.Policy.Flatten && next != "" {
		follow := s.conversation(next)
		if !assignSmartLineage(t.row) && !assignSmartLineage(follow) {
			t.id, t.row = "", nil
			return false, nil
		}
		if next == t.id {
			return false, AssignmentError("redirect_cycle")
		}
		if assignTruthy(follow["sync_merged_into"]) {
			return false, AssignmentError("redirect_chain_too_long")
		}
		if follow == nil || assignAny(follow, "deleted", "discarded") || s.tombstone(next) {
			return false, AssignmentError("source_deleted")
		}
		t.id, t.row = next, follow
		return true, nil
	}
	if assignTruthy(t.row["deleted"]) && assignText(assignObject(t.row["smart_merge"]), "role") == "donor" {
		var err error
		t.id, t.row, err = s.anchor(t.id)
		return false, err
	}
	return false, nil
}

func assignTargetUsable(row, incoming AssignmentRow, policy AssignmentPolicy) bool {
	if row == nil || assignTruthy(row["deleted"]) || !assignSamePartition(row, incoming, policy.CaptureCoverage) ||
		!BatchTargetContains(row, incoming) {
		return false
	}
	if !policy.RecordedTime {
		return true
	}
	start, end := assignRecordedSpan(row)
	incomingEnd := assignTime(incoming, "finished_at")
	if end.IsZero() && assignText(row, "status") == "in_progress" && !assignCurated(row) &&
		assignTime(row, "created_at").Sub(incomingEnd) > assignmentGap {
		return false
	}
	return !incomingEnd.Before(assignFirstTime(start, assignTime(row, "started_at")).Add(-assignmentGap))
}

func assignSameDomain(a, b AssignmentRow) bool {
	return assignText(a, "capture_time_trust") != "untrusted" && assignText(b, "capture_time_trust") != "untrusted" ||
		assignText(a, "id") != "" && assignText(a, "id") == assignText(b, "id")
}

func assignSamePartition(a, b AssignmentRow, captureCoverage bool) bool {
	for _, key := range []string{"source", "client_device_id", "sync_clock_run"} {
		if !assignEqual(a[key], b[key]) {
			return false
		}
	}
	return assignTruthy(a["is_locked"]) == assignTruthy(b["is_locked"]) &&
		(!captureCoverage || assignCompatibleKeys(a, b))
}

// BatchTargetContains checks the pinned start and, when sealed, the end of a native recording.
func BatchTargetContains(row, incoming AssignmentRow) bool {
	if assignText(row, "record_lane_owner") != "batch_live_v1" {
		return true
	}
	start, end := assignTime(incoming, "started_at"), assignTime(incoming, "finished_at")
	lower, upper := assignTime(row, "started_at"), assignTime(row, "finished_at")
	if start.IsZero() || end.IsZero() || lower.IsZero() || end.Before(start) {
		return false
	}
	for _, segment := range assignList(incoming["transcript_segments"]) {
		if !assignPlaced(segment) {
			return false
		}
	}
	speechStart, speechEnd := assignRecordedSpan(incoming)
	start, end = assignEarlier(start, speechStart), assignLater(end, speechEnd)
	return !start.Before(lower) && (!assignTruthy(row["record_audio_closed"]) || !end.After(upper))
}

// live_overlap.py:134-222 requires recorded overlap and stable choice.
func (s *assignSnapshot) chooseLive() (string, AssignmentRow) {
	var best AssignmentRow
	var bestScore float64
	for _, cid := range s.LiveCandidateIDs {
		row := s.conversation(cid)
		if row == nil || s.excluded[cid] || s.tombstone(cid) {
			continue
		}
		if score := assignLiveScore(row, s.Incoming, s.Policy.CaptureCoverage); score > 0 &&
			(score > bestScore || score == bestScore && assignRowOrder(row, best) < 0) {
			best, bestScore = row, score
		}
	}
	return assignText(best, "id"), best
}

func assignLiveScore(row, incoming AssignmentRow, captureCoverage bool) float64 {
	if !BatchTargetContains(row, incoming) || !assignSameDomain(row, incoming) ||
		!assignSamePartition(row, incoming, captureCoverage) ||
		assignTruthy(row["deleted"]) || assignTruthy(row["sync_merged_into"]) {
		return 0
	}
	status := assignText(row, "status")
	if status != "completed" && status != "in_progress" && status != "processing" {
		return 0
	}
	keyed := captureCoverage && status == "in_progress" && assignSameExplicitKey(row, incoming)
	live := assignTruthy(row["sync_live_target"]) || assignText(assignObject(row["capture_evidence"]), "origin") == "live"
	if !keyed && (!live || !assignTruthy(row["has_content"]) || !assignTruthy(incoming["client_device_id"])) {
		return 0
	}
	a, b := assignConversationSpan(row)
	c, d := assignConversationSpan(incoming)
	overlap := minTime(b, d).Sub(assignLater(a, c)).Seconds()
	if keyed {
		return max(overlap, 1e-9)
	}
	return max(overlap, 0)
}

func minTime(a, b time.Time) time.Time {
	if a.Before(b) {
		return a
	}
	return b
}

func assignRowOrder(a, b AssignmentRow) int {
	if order := assignTime(a, "started_at").Compare(assignTime(b, "started_at")); order != 0 {
		return order
	}
	return cmp.Compare(assignText(a, "id"), assignText(b, "id"))
}

func assignCurated(row AssignmentRow) bool {
	return assignAny(row, "sync_relevance_user_kept", "has_photos", "photos", "user_title", "starred", "folder_user_set")
}

func assignAny(row AssignmentRow, keys ...string) bool {
	for _, key := range keys {
		if assignTruthy(row[key]) {
			return true
		}
	}
	return false
}

func assignAutoMergeable(row AssignmentRow) bool {
	role := assignText(assignObject(row["smart_merge"]), "role")
	visibility := row["visibility"]
	return assignTruthy(row["sync_content_revision"]) && role != "survivor" &&
		!assignAny(row, "v3_derived", "sync_live_target", "has_photos", "user_title", "starred", "folder_user_set", "sync_relevance_user_kept", "has_transcript_corrections") &&
		(visibility == nil || visibility == "private")
}

func assignSeparated(start, before, after time.Time) bool {
	return !start.IsZero() && (!before.IsZero() && start.Before(before) || !after.IsZero() && !start.Before(after))
}

func assignIntervalMatches(row AssignmentRow, start, end time.Time, incoming AssignmentRow) bool {
	left, right := assignTime(row, "started_at"), assignTime(row, "finished_at")
	return !left.IsZero() && !right.IsZero() && assignSameDomain(row, incoming) && assignSamePartition(row, incoming, false) &&
		left.Sub(end) < assignmentGap && start.Sub(right) < assignmentGap
}

type assignMatch struct {
	start, end   time.Time
	rows         map[string]AssignmentRow
	receiptOwner string
	target       assignmentTarget
}

func (s *assignSnapshot) match(t assignmentTarget) (assignMatch, error) {
	if s.excluded[t.id] {
		t.id, t.row = "", nil
	}
	if !s.isolated && t.anchor != nil && !assignAutoMergeable(t.anchor) && t.anchorID != t.id {
		return assignMatch{}, AssignmentError("superseded")
	}
	m := assignMatch{start: assignTime(s.Incoming, "started_at"), end: assignTime(s.Incoming, "finished_at"),
		rows: map[string]AssignmentRow{}, receiptOwner: t.id, target: t}
	if s.isolated {
		m.start, m.end = s.extentStart, s.extentEnd
	}
	switch {
	case t.id != "":
		m.rows[t.id] = t.row
		m.includeTarget(s.Policy.RecordedTime)
	case s.custodyAnchor != "":
		m.receiptOwner = s.custodyAnchor
	case !s.excluded[t.anchorID] && assignTruthy(t.anchor["manual_speaker_assignments"]):
		m.receiptOwner = t.anchorID
	}
	for {
		ids := s.matchCandidates(m)
		if len(ids) == 0 {
			return m, nil
		}
		if m.receiptOwner == "" {
			m.receiptOwner = s.findReceiptOwner(ids)
		}
		if !s.expandMatch(&m, ids) {
			return m, nil
		}
	}
}

func (m *assignMatch) includeTarget(recordedTime bool) {
	start, end := assignTime(m.target.row, "started_at"), assignTime(m.target.row, "finished_at")
	if recordedTime {
		start, end = assignRecordedSpan(m.target.row)
		end = assignRecordedEnd(m.target.row, end)
	}
	m.start, m.end = assignEarlier(m.start, start), assignLater(m.end, end)
}

func (s *assignSnapshot) expandMatch(m *assignMatch, ids []string) bool {
	before := len(m.rows)
	for _, cid := range ids {
		row := s.conversation(cid)
		if assignTruthy(row["manual_speaker_assignments"]) && cid != m.receiptOwner {
			continue
		}
		m.rows[cid] = row
		m.start = assignEarlier(m.start, assignTime(row, "started_at"))
		m.end = assignLater(m.end, assignTime(row, "finished_at"))
	}
	return len(m.rows) > before
}

func (s *assignSnapshot) findReceiptOwner(ids []string) string {
	var first AssignmentRow
	for _, cid := range ids {
		row := s.conversation(cid)
		if assignTruthy(row["manual_speaker_assignments"]) && (first == nil || assignRowOrder(row, first) < 0) {
			first = row
		}
	}
	return assignText(first, "id")
}

func (s *assignSnapshot) matchCandidates(m assignMatch) []string {
	if s.isolated {
		cid := assignText(s.Incoming, "id")
		if m.rows[cid] == nil && s.canMatch(m, cid) {
			return []string{cid}
		}
		return nil
	}
	ids := map[string]bool{}
	t := m.target
	for _, id := range []string{s.CandidateID, assignText(s.Incoming, "id"), t.anchorID, t.hint} {
		if id != "" {
			ids[id] = true
		}
	}
	for id, row := range s.indexEntries(m.start, m.end) {
		if assignIntervalMatches(row, m.start, m.end, s.Incoming) {
			ids[id] = true
		}
	}
	var result []string
	for _, cid := range slices.Sorted(maps.Keys(ids)) {
		if !s.excluded[cid] && m.rows[cid] == nil && s.canMatch(m, cid) {
			result = append(result, cid)
		}
	}
	return result
}

func (s *assignSnapshot) canMatch(m assignMatch, cid string) bool {
	raw := s.conversation(cid)
	if raw == nil || assignTruthy(raw["deleted"]) || s.tombstone(cid) ||
		!assignIntervalMatches(raw, m.start, m.end, s.Incoming) ||
		s.Policy.CaptureCoverage && !assignCompatibleKeys(raw, s.Incoming) {
		return false
	}
	t := m.target
	return (assignAutoMergeable(raw) || cid == t.id) &&
		(cid == t.anchorID || cid == t.id || cid == t.hint || !assignSeparated(assignTime(raw, "started_at"), s.EndBefore, s.EndAfter)) &&
		(t.row == nil || BatchTargetContains(t.row, raw))
}

// assignment.py:654-709 protects explicit identities, the one manual receipt
// owner and the earliest processed row (when that policy is active).
func assignCanonical(m assignMatch, incomingID string, protectProcessed bool) string {
	if m.target.id != "" {
		return m.target.id
	}
	if m.rows[m.receiptOwner] != nil {
		return m.receiptOwner
	}
	if protectProcessed && assignAlreadyProcessed(m.rows[m.target.anchorID]) {
		return m.target.anchorID
	}
	if protectProcessed {
		if id := assignEarliest(m.rows, true); id != "" {
			return id
		}
	}
	if id := assignEarliest(m.rows, false); id != "" {
		return id
	}
	return incomingID
}

func assignEarliest(rows map[string]AssignmentRow, processedOnly bool) string {
	var first AssignmentRow
	for _, row := range rows {
		if (!processedOnly || assignAlreadyProcessed(row)) && (first == nil || assignRowOrder(row, first) < 0) {
			first = row
		}
	}
	return assignText(first, "id")
}
