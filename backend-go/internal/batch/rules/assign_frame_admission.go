package rules

import (
	"maps"
	"math"
)

// AssignmentCoverage contains the manifest runs and the covered frame ranges
// observed for those exact keys. The slices are aligned by run index.
type AssignmentCoverage struct {
	CaptureAt                          float64
	ClientDeviceID, RecordingSessionID string
	Runs                               []AssignmentCoverageRun
}

// AssignmentCoverageRun is one authenticated manifest run and the authority's
// normalized covered ranges for that run's capture key.
type AssignmentCoverageRun struct {
	CaptureRoot, Channel                            string
	Epoch, Start, End, SampleStart, SamplesPerFrame int64
	Covered                                         []AssignmentFrameRange
}

// AssignmentFrameRange is a half-open source-frame interval.
type AssignmentFrameRange struct{ Start, End int64 }

// AdmitAssignmentFrames reproduces batch_coverage.py:118-167 once the caller
// has materialized coverage for the manifest keys. A nonempty touched range
// must be fully proven; partially covered words remain in the input.
func AdmitAssignmentFrames(incoming AssignmentRow, coverage AssignmentCoverage) AssignmentRow {
	out := maps.Clone(incoming)
	segments := assignList(incoming["transcript_segments"])
	receipts, kept := make([]AssignmentRow, 0), make([]AssignmentRow, 0, len(segments))
	shift := assignmentTimestamp(assignTime(incoming, "started_at")) - coverage.CaptureAt
	for _, seg := range segments {
		start := int64(math.RoundToEven((shift + assignNumber(seg, "start")) * 16000))
		end := int64(math.RoundToEven((shift + assignNumber(seg, "end")) * 16000))
		receipt, proven := assignAdmittedFrameReceipt(seg, coverage.Runs, start, end)
		if receipt != nil {
			receipts = append(receipts, receipt)
		}
		if !proven {
			kept = append(kept, seg)
		}
	}
	if len(receipts) > 0 {
		evidence := assignMergeReceipts(receipts)
		evidence["client_device_id"] = assignOptional(coverage.ClientDeviceID)
		evidence["recording_session_id"] = assignOptional(coverage.RecordingSessionID)
		out["capture_evidence"] = evidence
	}
	out["transcript_segments"] = kept
	return out
}

func assignAdmittedFrameReceipt(segment AssignmentRow, runs []AssignmentCoverageRun, start, end int64) (AssignmentRow, bool) {
	for _, run := range runs {
		if run.SamplesPerFrame <= 0 || run.Start < 0 || run.End <= run.Start ||
			run.End-run.Start > math.MaxInt64/run.SamplesPerFrame || run.SampleStart < 0 ||
			!assignRoot(run.CaptureRoot) || run.Epoch < 0 {
			continue
		}
		if start < run.SampleStart || end <= start || end-run.SampleStart > (run.End-run.Start)*run.SamplesPerFrame {
			continue
		}
		first, firstOffset := (start-run.SampleStart)/run.SamplesPerFrame, (start-run.SampleStart)%run.SamplesPerFrame
		last, lastOffset := (end-run.SampleStart)/run.SamplesPerFrame, (end-run.SampleStart)%run.SamplesPerFrame
		first, last = run.Start+first, run.Start+last
		exclusive := last
		if lastOffset > 0 {
			exclusive++
		}
		ranges := make([]assignmentFrames, len(run.Covered))
		for i, span := range run.Covered {
			ranges[i] = assignmentFrames{span.Start, span.End}
		}
		receipt := AssignmentRow{"segment_id": assignText(segment, "id"), "capture_root": run.CaptureRoot,
			"channel": run.Channel, "clock_epoch": run.Epoch, "rate_hz": 16000, "producer_revision": "batch_projection_v1",
			"source_start_frame": first, "source_start_offset": firstOffset, "source_end_frame": last, "source_end_offset": lastOffset}
		return receipt, assignFramesCover(assignmentFrames{first, exclusive}, ranges)
	}
	return nil, false
}
