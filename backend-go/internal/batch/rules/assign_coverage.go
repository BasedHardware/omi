package rules

import (
	"cmp"
	"encoding/json"
	"maps"
	"math"
	"slices"
	"strings"
)

// capture/identity.py:10-75. Detailed capture positions outrank coarse keys.
type assignmentCaptureKey struct{ root, channel, epoch, device, session string }

func assignCaptureKeys(row AssignmentRow) map[assignmentCaptureKey]bool {
	env := assignObject(row["capture_evidence"])
	runs := append(slices.Clone(assignList(env["runs"])), assignList(env["receipts"])...)
	if len(runs) == 0 {
		runs = []AssignmentRow{env}
	}
	keys := map[assignmentCaptureKey]bool{}
	for _, run := range runs {
		if root := assignText(run, "capture_root"); root != "" {
			channel := assignText(run, "channel")
			if channel == "" {
				channel = "default"
			}
			epoch := assignText(run, "clock_epoch")
			if epoch == "" {
				epoch = "default"
				if assignNumeric(run, "clock_epoch") {
					epoch = assignIntString(run, "clock_epoch")
				}
			}
			device := assignText(row, "client_device_id")
			if device == "" {
				device = assignText(env, "client_device_id")
			}
			keys[assignmentCaptureKey{root, channel, epoch, device, assignRecordingSession(row)}] = true
		}
	}
	return keys
}

func assignRecordingSession(row AssignmentRow) string {
	for _, item := range []AssignmentRow{row, assignObject(row["capture_evidence"]), assignObject(row["external_data"])} {
		if session := assignText(item, "recording_session_id"); session != "" {
			return session
		}
	}
	return ""
}

func assignCompatibleKeys(a, b AssignmentRow) bool {
	left, right := assignRecordingSession(a), assignRecordingSession(b)
	if left != "" && right != "" && left != right {
		return false
	}
	x, y := assignCaptureKeys(a), assignCaptureKeys(b)
	if len(x) == 0 && len(y) == 0 {
		return true
	}
	for key := range x {
		if y[key] {
			return true
		}
	}
	return false
}

func assignSameExplicitKey(a, b AssignmentRow) bool {
	return len(assignCaptureKeys(a)) > 0 && len(assignCaptureKeys(b)) > 0 && assignCompatibleKeys(a, b)
}

func assignPersistIdentity(result, incoming, current AssignmentRow) {
	session := assignRecordingSession(current)
	if session == "" {
		session = assignRecordingSession(incoming)
	}
	if session == "" {
		return
	}
	external := maps.Clone(assignObject(result["external_data"]))
	if external == nil {
		external = AssignmentRow{}
	}
	if _, exists := external["recording_session_id"]; !exists {
		external["recording_session_id"] = session
	}
	result["external_data"] = external
}

// assignment.py:995-1011 and capture_evidence.py:496-533 merge bounded
// receipts without allowing an incoming sync envelope to replace the live run
// reference during donor transfer.
func assignMergeEvidence(incoming AssignmentRow, m assignMatch, records []string, current AssignmentRow, donorPolicy bool) AssignmentRow {
	if live := assignObject(current["capture_evidence"]); donorPolicy && len(records) > 1 && assignText(live, "origin") == "live" {
		return live
	}
	contributors := make([]AssignmentRow, 0, len(records)+1)
	for _, cid := range records {
		contributors = append(contributors, assignObject(m.rows[cid]["capture_evidence"]))
	}
	contributors = append(contributors, incoming)
	incomplete := false
	receipts := make([]AssignmentRow, 0)
	for _, env := range contributors {
		incomplete = incomplete || assignText(env, "capability") != "source_position" || assignText(env, "coverage") == "incomplete"
		receipts = append(receipts, assignList(env["receipts"])...)
	}
	if len(receipts) == 0 {
		return incoming
	}
	merged := assignMergeReceipts(receipts)
	if incomplete {
		merged["coverage"] = "incomplete"
	}
	return merged
}

func assignMergeReceipts(receipts []AssignmentRow) AssignmentRow {
	seen := map[[3]string]AssignmentRow{}
	unique := make([]AssignmentRow, 0, len(receipts))
	for _, receipt := range receipts {
		key := [3]string{assignText(receipt, "segment_id"), assignText(receipt, "capture_root"), assignIntString(receipt, "clock_epoch")}
		if other, exists := seen[key]; exists {
			if !assignEqual(other, receipt) {
				return assignUnknownEvidence("sync_conflict")
			}
			continue
		}
		seen[key] = receipt
		unique = append(unique, receipt)
	}
	merged := AssignmentRow{"version": 1, "capability": "source_position", "coverage": "mapped", "origin": "sync_vad"}
	for i := range unique {
		merged["receipts"] = unique[:i+1]
		b, err := json.Marshal(merged)
		if err != nil || len(b) > 4096 {
			if i == 0 {
				return assignUnknownEvidence("sync_overflow")
			}
			merged["receipts"], merged["coverage"] = unique[:i], "incomplete"
			break
		}
	}
	return merged
}

func assignUnknownEvidence(origin string) AssignmentRow {
	return AssignmentRow{"version": 1, "capability": "unknown", "coverage": "unknown", "origin": origin, "reason": "missing_source_position"}
}

func assignReceipts(env AssignmentRow) []AssignmentRow {
	if !assignNumeric(env, "version") || assignNumber(env, "version") != 1 || assignText(env, "capability") != "source_position" ||
		assignText(env, "origin") != "sync_vad" || !assignCoverageState(env) {
		return nil
	}
	receipts := assignList(env["receipts"])
	if len(receipts) > 64 {
		return nil
	}
	return receipts
}

func assignCoverageState(env AssignmentRow) bool {
	state := assignText(env, "coverage")
	return state == "mapped" || state == "incomplete"
}

func assignRoot(s string) bool {
	s = strings.TrimPrefix(strings.TrimPrefix(s, "urn:"), "uuid:")
	s = strings.ReplaceAll(strings.Trim(s, "{}"), "-", "")
	return len(s) == 32 && strings.Trim(strings.ToLower(s), "0123456789abcdef") == ""
}

type assignmentFrames struct{ start, end int64 }
type assignmentFrameReceipt struct {
	root                                 string
	epoch, rate                          int64
	first, last, firstOffset, lastOffset int64
}

func assignFrameInt(row AssignmentRow, key string) (int64, bool) {
	if !assignNumeric(row, key) {
		return 0, false
	}
	value := assignNumber(row, key)
	if !assignFinite(value) || math.Trunc(value) != value || value < 0 || value >= math.MaxInt64 {
		return 0, false
	}
	return int64(value), true
}

func assignFrameValues(row AssignmentRow, keys ...string) ([]int64, bool) {
	values := make([]int64, len(keys))
	for i, key := range keys {
		value, ok := assignFrameInt(row, key)
		if !ok {
			return nil, false
		}
		values[i] = value
	}
	return values, true
}

func assignFrameReceipt(row AssignmentRow) (assignmentFrameReceipt, bool) {
	root := assignText(row, "capture_root")
	values, ok := assignFrameValues(row, "clock_epoch", "rate_hz", "source_start_frame", "source_end_frame",
		"source_start_offset", "source_end_offset")
	if !ok || !assignRoot(root) || assignText(row, "channel") != "mono" {
		return assignmentFrameReceipt{}, false
	}
	r := assignmentFrameReceipt{root, values[0], values[1], values[2], values[3], values[4], values[5]}
	return r, r.rate > 0 && (r.last > r.first || r.last == r.first && r.lastOffset > r.firstOffset)
}

func (r assignmentFrameReceipt) touched() assignmentFrames {
	end := r.last
	if r.lastOffset > 0 {
		end++
	}
	return assignmentFrames{r.first, end}
}

// capture_repeat_evidence.py and committed_coverage.py. Uncertain identity,
// partial ranges or malformed matching runs authorize no suppression.
func assignCoveredIndices(incoming []AssignmentRow, src, live AssignmentRow) map[int]bool {
	proven := map[int]bool{}
	receipts := assignReceipts(src)
	if len(incoming) > 64 || len(receipts) == 0 {
		return proven
	}
	unique := assignUniqueReceipts(incoming, receipts)
	for i, row := range incoming {
		receipt, ok := assignFrameReceipt(unique[assignText(row, "id")])
		if ok && assignFramesCover(receipt.touched(), assignCommittedRanges(live, receipt)) {
			proven[i] = true
		}
	}
	return proven
}

func assignUniqueReceipts(segments, receipts []AssignmentRow) map[string]AssignmentRow {
	ids := map[string]int{}
	for _, row := range segments {
		ids[assignText(row, "id")]++
	}
	unique := map[string]AssignmentRow{}
	counts := map[string]int{}
	for _, receipt := range receipts {
		if id := assignText(receipt, "segment_id"); id != "" && ids[id] == 1 {
			counts[id]++
			if counts[id] == 1 {
				unique[id] = receipt
			} else {
				delete(unique, id)
			}
		}
	}
	return unique
}

func assignCommittedRanges(env AssignmentRow, r assignmentFrameReceipt) []assignmentFrames {
	runs := assignList(env["runs"])
	if len(runs) == 0 || len(runs) > 32 || !assignValidLiveEnvelope(env) {
		return nil
	}
	lifetime := assignObject(env["lifetime"])
	anchor := assignLifetimeAnchor(assignList(lifetime["history"]), r)
	if anchor == nil {
		return nil
	}
	var ranges []assignmentFrames
	var startSPF, endSPF int64
	for _, run := range runs {
		if !assignMatchingRun(run, r) {
			continue
		}
		span, spf, ok := assignValidatedRun(run, anchor, r.rate)
		if !ok {
			return nil
		}
		if startSPF == 0 && span.start <= r.first && r.first < span.end {
			startSPF = spf
		}
		if endSPF == 0 && span.start <= r.last && r.last < span.end {
			endSPF = spf
		}
		ranges = append(ranges, span)
	}
	if startSPF == 0 || r.firstOffset >= startSPF || r.lastOffset > 0 && (endSPF == 0 || r.lastOffset > endSPF) {
		return nil
	}
	return ranges
}

func assignValidLiveEnvelope(env AssignmentRow) bool {
	lifetime := assignObject(env["lifetime"])
	ev, evOK := assignFrameValues(env, "version", "conflicts")
	lv, lvOK := assignFrameValues(lifetime, "version", "conflicts")
	return evOK && lvOK && ev[0] == 1 && ev[1] == 0 && lv[0] == 1 && lv[1] == 0 && lifetime["complete"] == true &&
		assignText(env, "proof") == "committed_transcript_v1" && assignText(env, "capability") == "source_position" &&
		assignText(env, "origin") == "live" && assignCoverageState(env)
}

func assignLifetimeAnchor(history []AssignmentRow, r assignmentFrameReceipt) AssignmentRow {
	if len(history) == 0 || len(history) > 16 {
		return nil
	}
	seen := map[[2]string]bool{}
	var anchor AssignmentRow
	for _, entry := range history {
		values, ok := assignFrameValues(entry, "clock_epoch", "source_frame_start", "source_frame_end", "rate_hz")
		root := assignText(entry, "capture_root")
		key := [2]string{root, assignIntString(entry, "clock_epoch")}
		if !ok || !assignRoot(root) || seen[key] || values[2] <= values[1] || values[3] <= 0 || !assignValidWall(entry) {
			return nil
		}
		seen[key] = true
		if assignMatchingRun(entry, r) && values[3] == r.rate {
			anchor = entry
		}
	}
	return anchor
}

func assignMatchingRun(row AssignmentRow, r assignmentFrameReceipt) bool {
	epoch, ok := assignFrameInt(row, "clock_epoch")
	return ok && epoch == r.epoch && assignText(row, "capture_root") == r.root
}

func assignValidWall(row AssignmentRow) bool {
	a, b := assignNumber(row, "receipt_wall_start"), assignNumber(row, "receipt_wall_end")
	return assignFinite(a) && assignFinite(b) && a > 0 && b >= a
}

func assignValidatedRun(run, anchor AssignmentRow, rate int64) (assignmentFrames, int64, bool) {
	values, ok := assignFrameValues(run, "source_frame_start", "source_frame_end", "decoded_sample_start", "decoded_sample_end",
		"samples_per_frame", "rate_hz")
	if !ok || !assignValidWall(run) || assignText(run, "channel") != "mono" || values[5] != rate {
		return assignmentFrames{}, 0, false
	}
	start, end, samples, spf := values[0], values[1], values[3]-values[2], values[4]
	if end <= start || spf <= 0 || samples <= 0 || samples%spf != 0 || samples/spf != end-start {
		return assignmentFrames{}, 0, false
	}
	wallStart, wallEnd := assignNumber(run, "receipt_wall_start"), assignNumber(run, "receipt_wall_end")
	duration := float64(samples) / float64(rate)
	valid := duration <= 30 && math.Abs(wallEnd-wallStart-duration) <= 2 &&
		assignNumber(anchor, "source_frame_start") <= float64(start) && float64(end) <= assignNumber(anchor, "source_frame_end") &&
		assignNumber(anchor, "receipt_wall_start") <= wallStart && wallEnd <= assignNumber(anchor, "receipt_wall_end")
	return assignmentFrames{start, end}, spf, valid
}

func assignFramesCover(want assignmentFrames, ranges []assignmentFrames) bool {
	slices.SortFunc(ranges, func(a, b assignmentFrames) int { return cmp.Compare(a.start, b.start) })
	cursor := want.start
	for _, span := range ranges {
		if span.start > cursor {
			return false
		}
		cursor = max(cursor, span.end)
		if cursor >= want.end {
			return true
		}
	}
	return false
}

// RecordingWindow is half open. Never round a conversation boundary into a frame.
type RecordingWindow struct {
	ID    string  `json:"id"`
	Start float64 `json:"start"`
	End   float64 `json:"end"`
}

// RecordingCuts returns one continuous frame range per conversation, in capture order.
// Ambiguous ownership, holes and incomplete tombstones refuse the entire file.
func RecordingCuts(edges []float64, rows, deleted []RecordingWindow, trusted bool) ([]RecordingCut, bool) {
	if !trusted || len(edges) < 2 || len(edges) > 200001 || len(rows) == 0 || len(rows) > 16 || len(deleted) > 64 {
		return nil, false
	}
	if !recordingWindowsAllowed(edges, rows, deleted) {
		return nil, false
	}
	// A frame may straddle a shared boundary, but never bridge a real
	// gap or overlap. Only the outermost frames may overhang the file's windows.
	rows = slices.Clone(rows)
	slices.SortFunc(rows, func(a, b RecordingWindow) int { return cmp.Compare(a.Start, b.Start) })
	for i := 1; i < len(rows); i++ {
		if rows[i-1].End != rows[i].Start {
			return nil, false
		}
	}
	return cutRecordingFrames(edges, rows)
}

func recordingWindowsAllowed(edges []float64, rows, deleted []RecordingWindow) bool {
	for _, r := range append(slices.Clone(rows), deleted...) {
		if r.ID == "" || !(r.Start > 0 && r.Start < r.End && r.End < math.MaxFloat64) {
			return false
		}
	}
	for _, d := range deleted {
		if d.Start < edges[len(edges)-1] && d.End > edges[0] {
			return false
		}
		for _, r := range rows {
			if r.ID == d.ID {
				return false
			}
		}
	}
	return true
}

func cutRecordingFrames(edges []float64, rows []RecordingWindow) ([]RecordingCut, bool) {
	var cuts []RecordingCut
	seen := map[string]bool{}
	for i, a := range edges[:len(edges)-1] {
		b := edges[i+1]
		if !(a > 0 && a < b && b-a <= 0.121) {
			return nil, false
		}
		// Greatest overlap wins. At an exact tie the earlier window wins.
		id, best := "", 0.0
		for _, r := range rows {
			overlap := min(b, r.End) - max(a, r.Start)
			if overlap > best {
				id, best = r.ID, overlap
			}
		}
		if id == "" {
			return nil, false
		}
		if len(cuts) == 0 || cuts[len(cuts)-1].ID != id {
			if seen[id] {
				return nil, false
			}
			seen[id] = true
			cuts = append(cuts, RecordingCut{ID: id, First: i})
		}
		cuts[len(cuts)-1].Limit = i + 1
	}
	return cuts, true
}

// RecordingCut indexes the original framed upload, never decoded samples.
type RecordingCut struct {
	ID    string `json:"id"`
	First int    `json:"first"`
	Limit int    `json:"limit"`
}
