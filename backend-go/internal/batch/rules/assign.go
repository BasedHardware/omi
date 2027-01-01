package rules

import (
	"cmp"
	"maps"
	"slices"
	"time"
)

// AssignmentError is a bounded reason from the decoded assignment rules.
type AssignmentError string

func (e AssignmentError) Error() string { return string(e) }

// PlanAssignment implements the pure decision in assignment.py:260-1537.
// Rows are observed decoded documents, keyed by owner-relative path. A nil
// row is a witnessed absence. Adapters should enable RequireReadWitnesses
// and repeat with the requested reads until PointReads is empty.
func PlanAssignment(in AssignmentInput) (AssignmentPlan, error) {
	in.Incoming = maps.Clone(in.Incoming)
	if in.Policy.CaptureCoverage && in.Coverage != nil {
		in.Incoming = AdmitAssignmentFrames(in.Incoming, *in.Coverage)
		if len(assignList(in.Incoming["transcript_segments"])) == 0 && in.Replacement == nil {
			return AssignmentPlan{Empty: true}, nil
		}
	}
	if in.Policy.V3 {
		assignMarkV3(in.Incoming, in.Now)
	}
	if !in.ArrivalAt.IsZero() {
		in.Incoming["arrival_at"] = in.ArrivalAt
	}
	indices := map[string]int{}
	for index, seg := range assignList(in.Incoming["transcript_segments"]) {
		indices[assignText(seg, "id")] = index
	}
	s := assignSnapshot{AssignmentInput: in, excluded: map[string]bool{}, reads: map[string]bool{}, inputIndices: indices}
	out, err := s.plan()
	if in.RequireReadWitnesses {
		var missing []string
		for path := range s.reads {
			if _, observed := in.Rows[path]; !observed {
				missing = append(missing, path)
			}
		}
		if len(missing) > 0 {
			slices.Sort(missing)
			return AssignmentPlan{PointReads: missing}, nil
		}
	}
	return out, err
}

func (s *assignSnapshot) plan() (AssignmentPlan, error) {
	if assignText(s.Incoming, "id") == "" || assignTime(s.Incoming, "started_at").IsZero() || assignTime(s.Incoming, "finished_at").IsZero() {
		return AssignmentPlan{}, AssignmentError("invalid_assignment_input")
	}
	t, err := s.target()
	if err != nil {
		return AssignmentPlan{}, err
	}
	return s.planWithSize(t)
}

func (s *assignSnapshot) planMerge(t assignmentTarget) (AssignmentPlan, error) {
	for {
		m, err := s.match(t)
		if err != nil {
			return AssignmentPlan{}, err
		}
		canonical := assignCanonical(m, assignText(s.Incoming, "id"), s.Policy.MergeBeforeProcessing)
		excluded := false
		for cid, row := range m.rows {
			if cid != canonical && s.Policy.MergeBeforeProcessing && assignAlreadyProcessed(row) {
				s.excluded[cid], excluded = true, true
			}
		}
		if excluded || s.keepDeviceOriginals(m, canonical) {
			continue
		}
		return s.writeMerge(m, canonical)
	}
}

// keepDeviceOriginals leaves a conversation with archived phone audio where it is
// (SCA-9435) and plans again, so the incoming audio still lands. A retry already
// held by such a conversation goes back to it. Mirrors Python assignment.py.
func (s *assignSnapshot) keepDeviceOriginals(m assignMatch, canonical string) bool {
	held := func(id string) bool {
		return id != canonical && assignTruthy(m.rows[id]["record_wal_device_original_v1"])
	}
	anchor, replan := m.target.anchorID, false
	for id := range m.rows {
		if id != anchor && (held(anchor) || held(id)) {
			s.excluded[id], replan = true, true
		}
	}
	return replan
}

func (s *assignSnapshot) writeMerge(m assignMatch, canonical string) (AssignmentPlan, error) {
	current := m.rows[canonical]
	if current == nil && s.tombstone(canonical) {
		return AssignmentPlan{}, AssignmentError("source_deleted")
	}
	result := maps.Clone(s.Incoming)
	if current != nil {
		result = maps.Clone(current)
	}
	result["id"] = canonical
	live := m.target.id != "" && (assignTruthy(m.target.row["sync_live_target"]) ||
		assignText(assignObject(m.target.row["smart_merge"]), "role") == "survivor" ||
		!assignTruthy(m.target.row["sync_content_revision"]))
	result["sync_live_target"] = live
	origin := m.start
	if live {
		origin = assignTime(m.target.row, "started_at")
	} else {
		result["created_at"] = m.start
	}

	allocator := newAssignmentSpeakers(assignList(current["transcript_segments"]))
	records := slices.Sorted(maps.Keys(m.rows))
	existing := s.existing(m, records, canonical, origin, live, allocator)
	newSegments := assignTimestampSegments(s.Incoming, false)
	liveDedupe := live && s.Policy.LiveDedupe
	survivors, retry := s.surviving(m, current, existing, newSegments, origin, live, liveDedupe)
	if liveDedupe && len(survivors) == 0 && len(m.rows) == 1 {
		return AssignmentPlan{ConversationID: canonical, Conversation: current, Transcript: assignList(current["transcript_segments"]),
			Survivors: []AssignmentRow{}, Changes: map[string]AssignmentWrite{}, RepeatOnly: true, CompletionPending: retry}, nil
	}
	for _, segment := range survivors {
		allocator.assign(segment)
	}
	segments := assignRebase(existing, survivors, origin, live)
	result["started_at"], result["finished_at"] = origin, m.end
	receipt := assignObject(result["manual_speaker_assignments"])
	if !assignTruthy(s.Incoming["capture_evidence"]) {
		segments = assignJoinWordPieces(segments, survivors, receipt)
	}
	result["transcript_segments"] = assignApplyManual(segments, receipt)
	s.finishRow(result, current, m, records, len(survivors) > 0)
	if s.Policy.EndCheckpoint {
		assignLateTail(result, current, existing, survivors)
	}
	return s.stageMerge(result, current, m, records, survivors)
}

func (s *assignSnapshot) existing(m assignMatch, records []string, canonical string, origin time.Time, live bool,
	allocator *assignmentSpeakers) []AssignmentRow {
	order := append([]string{canonical}, records...)
	var existing []AssignmentRow
	for i, id := range order {
		if id == canonical && i > 0 {
			continue
		}
		segments := assignTimestampSegments(m.rows[id], true)
		for _, seg := range segments {
			if (id != canonical || !live) && !assignTruthy(seg["speaker_id_scope"]) {
				seg["speaker_id_scope"] = "legacy-conversation:" + id + ":" + assignIntString(seg, "speaker_id")
			}
			if id != canonical {
				allocator.assign(seg)
			}
			length := assignSegmentDuration(seg)
			start := assignNumber(seg, "timestamp") - assignmentTimestamp(origin)
			seg["start"], seg["end"] = start, start+length
		}
		if id != canonical && live && s.Policy.LiveDedupe {
			segments = assignDonorSurvivors(segments, m.rows[id], m.rows[canonical])
		} else {
			segments = assignLegacySurvivors(assignmentTimestamp(origin), existing, segments, 0, 0)
		}
		existing = append(existing, segments...)
	}
	return existing
}

func assignTimestampSegments(row AssignmentRow, stored bool) []AssignmentRow {
	segments := assignList(row["transcript_segments"])
	out := make([]AssignmentRow, 0, len(segments))
	origin := assignmentTimestamp(assignTime(row, "started_at"))
	for _, segment := range segments {
		if stored && !assignNumeric(segment, "start") {
			continue
		}
		copied := maps.Clone(segment)
		copied["timestamp"] = origin + assignNumber(segment, "start")
		out = append(out, copied)
	}
	return out
}

func assignRebase(existing, survivors []AssignmentRow, origin time.Time, pinned bool) []AssignmentRow {
	rows := make([]AssignmentRow, 0, len(existing)+len(survivors))
	for _, segment := range existing {
		rows = append(rows, maps.Clone(segment))
	}
	for _, segment := range survivors {
		rows = append(rows, maps.Clone(segment))
	}
	slices.SortStableFunc(rows, func(a, b AssignmentRow) int {
		if order := cmp.Compare(assignNumber(a, "timestamp"), assignNumber(b, "timestamp")); order != 0 {
			return order
		}
		if order := cmp.Compare(assignSegmentDuration(a), assignSegmentDuration(b)); order != 0 {
			return order
		}
		return cmp.Compare(assignText(a, "text"), assignText(b, "text"))
	})
	for _, row := range rows {
		start, duration := assignNumber(row, "timestamp")-assignmentTimestamp(origin), assignSegmentDuration(row)
		delete(row, "timestamp")
		row["start"], row["end"] = start, start+duration
		if pinned && start < 0 {
			row["audio_alignment"], row["audio_capture_run"] = "unplaced", nil
		}
	}
	return rows
}

func assignSegmentDuration(row AssignmentRow) float64 {
	return assignNumber(row, "end") - assignNumber(row, "start")
}

func (s *assignSnapshot) finishRow(result, current AssignmentRow, m assignMatch, records []string, landed bool) {
	rev := 0.0
	enhanced := assignProtection(s.Incoming) == "enhanced"
	private := assignTruthy(s.Incoming["private_cloud_sync_enabled"])
	finish := assignFirstTime(s.extentEnd, assignTime(s.Incoming, "finished_at"))
	_, end := assignRecordedSpan(result)
	finish = assignLater(finish, end)
	for _, cid := range records {
		row := m.rows[cid]
		rev = max(rev, assignNumber(row, "sync_content_revision"))
		enhanced = enhanced || assignProtection(row) == "enhanced"
		private = private || assignTruthy(row["private_cloud_sync_enabled"])
		finish = assignLater(finish, assignRecordedEnd(row, time.Time{}))
	}
	if s.Policy.RecordedTime {
		result["sync_recorded_end_at"], result["finished_at"] = finish, finish
	}
	result["sync_content_revision"] = int64(rev) + 1
	result["is_locked"], result["private_cloud_sync_enabled"] = assignTruthy(s.Incoming["is_locked"]), private
	result["data_protection_level"] = s.Incoming["data_protection_level"]
	if enhanced {
		result["data_protection_level"] = "enhanced"
	}
	if assignText(s.Incoming, "capture_time_trust") == "untrusted" {
		result["capture_time_trust"] = "untrusted"
	}
	if evidence := assignObject(s.Incoming["capture_evidence"]); evidence != nil {
		result["capture_evidence"] = assignMergeEvidence(evidence, m, records, current, s.Policy.LiveDedupe && assignTruthy(result["sync_live_target"]))
	}
	if s.Policy.CaptureCoverage {
		assignPersistIdentity(result, s.Incoming, current)
	}
	if !assignTruthy(result["geolocation"]) && assignTruthy(s.Incoming["geolocation"]) {
		result["geolocation"] = s.Incoming["geolocation"]
	}
	result["sync_merged_from"] = assignAncestry(m.rows, records, assignText(result, "id"))
	s.assignBridgeHold(result)
	s.assignProcessingHold(result, assignFirstTime(s.extentEnd, assignTime(s.Incoming, "finished_at")))
	assignVisibility(result, current == nil, landed || len(records) > 1, s.Policy.OccasionRelevance)
	assignWriteSpan(result, s.Incoming)
	if landed || len(records) > 1 {
		assignRearmSummary(current, result, s.Now, s.Policy)
		if assignTruthy(result["recording"]) {
			result["v3_speech_landed_at"] = s.Now
		}
	}
}

func assignProtection(row AssignmentRow) string {
	if level := assignText(row, "data_protection_level"); level != "" {
		return level
	}
	return "enhanced"
}

func assignAncestry(rows map[string]AssignmentRow, records []string, canonical string) []string {
	ancestors := map[string]bool{}
	for _, id := range records {
		if id != canonical {
			ancestors[id] = true
		}
		for _, ancestor := range assignStrings(rows[id]["sync_merged_from"]) {
			ancestors[ancestor] = true
		}
	}
	result := make([]string, 0, len(ancestors))
	return append(result, slices.Sorted(maps.Keys(ancestors))...)
}

// assignment.py:1508-1537 and :1568-1605 build one atomic group.
func (s *assignSnapshot) stageMerge(result, current AssignmentRow, m assignMatch, records []string, survivors []AssignmentRow) (AssignmentPlan, error) {
	canonical := assignText(result, "id")
	changes := map[string]AssignmentWrite{}
	custody, refused := s.assignCustody(result, m, records)
	if len(refused) > 0 {
		return s.replanCustody(m, refused)
	}
	if !s.stageCustodyCards(changes, m, custody) {
		return s.replanCustody(m, s.custodyDonorIDs(m))
	}
	changes["conversations/"+canonical] = assignCanonicalWrite(result, current)
	absorbed, err := s.stageRedirects(changes, canonical, m, records, custody)
	if err != nil {
		return AssignmentPlan{}, err
	}
	if survivors == nil {
		survivors = []AssignmentRow{}
	}
	plan := AssignmentPlan{ConversationID: canonical, Conversation: result, Created: current == nil, Transcript: assignList(result["transcript_segments"]),
		Survivors: survivors, Changes: changes, Absorbed: absorbed}
	s.indexEntries(m.start, m.end)
	s.writeIndex(&plan, result, m.rows)
	return plan, nil
}

func assignCanonicalWrite(result, current AssignmentRow) AssignmentWrite {
	payload := maps.Clone(result)
	delete(payload, "photos")
	if current == nil {
		return AssignmentWrite{"set", payload}
	}
	for _, field := range []string{"deleted", "sync_merged_into", "record_lane_owner", "uses_custom_stt", "private_cloud_sync_enabled"} {
		old, stored := current[field]
		value, planned := payload[field]
		if stored && planned && assignEqual(old, value) {
			delete(payload, field)
		}
	}
	return AssignmentWrite{"update", payload}
}

func (s *assignSnapshot) stageCustodyCards(changes map[string]AssignmentWrite, m assignMatch, custody map[string]AssignmentRow) bool {
	for id, patch := range custody {
		if m.rows[id] != nil {
			continue
		}
		path := "conversations/" + id
		write := AssignmentWrite{"update", patch}
		if s.StoredBytes != nil && s.StoredBytes(path, s.Rows[path], write) > assignmentAbsorptionByteBudget {
			return false
		}
		changes[path] = write
	}
	return true
}

func (s *assignSnapshot) stageRedirects(changes map[string]AssignmentWrite, canonical string, m assignMatch, records []string,
	custody map[string]AssignmentRow) ([]string, error) {
	ancestors, err := s.assignAncestorPatches(m, canonical)
	if err != nil {
		return nil, err
	}
	for id, patch := range ancestors {
		if assignRetainedWAL(s.conversation(id)) {
			return nil, AssignmentError("ancestry_flatten_rejected")
		}
		changes["conversations/"+id] = AssignmentWrite{"update", patch}
	}
	var absorbed []string
	for _, id := range records {
		if id == canonical {
			continue
		}
		row := m.rows[id]
		if assignRetainedWAL(row) || assignRetainedWAL(m.rows[canonical]) {
			return nil, AssignmentError("ancestry_flatten_rejected")
		}
		patch := assignDonorPatch(row, canonical, s.Policy.OccasionRelevance)
		maps.Copy(patch, custody[id])
		changes["conversations/"+id] = AssignmentWrite{"update", patch}
		absorbed = append(absorbed, id)
	}
	return absorbed, nil
}

func assignDonorPatch(row AssignmentRow, canonical string, occasion bool) AssignmentRow {
	patch := AssignmentRow{"deleted": true, "discarded": true, "summary_due_at": nil, "sync_merged_into": canonical,
		"sync_content_revision": int64(assignNumber(row, "sync_content_revision")) + 1}
	if occasion {
		patch["relevance_decision"] = AssignmentRow{"verdict": "absorbed", "decided_by": "policy", "reason": "sync_merge", "neighbor_id": canonical, "trigger": "sync_intake"}
	}
	return patch
}
