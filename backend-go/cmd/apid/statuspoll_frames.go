package main

import (
	"cmp"
	"context"
	"encoding/json"
	"math"
	"os"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/heldwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (b *batch) pollFrames(ctx context.Context, c apix.Call) bool {
	const key = "batch_frame_outcomes"
	for item := range strings.SplitSeq(os.Getenv("OMI_RELIABILITY_EXPERIMENTS"), ",") {
		switch strings.TrimSpace(item) {
		case "all", key:
			return true
		}
	}
	return b.flags != nil && (syncreceipts.Gate{Snapshot: b.flags.Snapshot}).Enabled(ctx, c, key)
}

// A run maps a half-open capture frame interval to samples within one unit.
type pollRun struct {
	synchttp.FrameRange
	sample, step int64
	unit         string
}

func frameOrder(a, b synchttp.FrameRange) int {
	return cmp.Or(cmp.Compare(a.Root, b.Root), cmp.Compare(a.Epoch, b.Epoch), cmp.Compare(a.Start, b.Start))
}

func frameClaims(lineage string) []synchttp.FrameRange {
	var record map[string]json.RawMessage
	if json.Unmarshal([]byte(lineage), &record) != nil || len(record) != 5 {
		return nil
	}
	for _, key := range []string{"recording_session_id", "audio_start_seconds", "audio_end_seconds", "geolocation"} {
		if _, ok := record[key]; !ok {
			return nil
		}
	}
	var claims map[string]json.RawMessage
	if json.Unmarshal(record["capture_evidence_claims"], &claims) != nil {
		return nil
	}
	var spans []synchttp.FrameRange
	for _, raw := range claims {
		var v struct {
			Root  string `json:"capture_root"`
			Epoch *int64 `json:"clock_epoch"`
			Start *int64 `json:"source_frame_start"`
			Count int64  `json:"frame_count"`
		}
		if json.Unmarshal(raw, &v) != nil || v.Root == "" || v.Epoch == nil || *v.Epoch < 0 || v.Start == nil || *v.Start < 0 || v.Count <= 0 || *v.Start > math.MaxInt64-v.Count {
			continue
		}
		spans = append(spans, synchttp.FrameRange{Root: v.Root, Epoch: *v.Epoch, Start: *v.Start, End: *v.Start + v.Count})
	}
	slices.SortFunc(spans, frameOrder)
	return spans
}

func frameRuns(raw string) []pollRun {
	var units map[string]json.RawMessage
	if json.Unmarshal([]byte(raw), &units) != nil {
		return nil
	}
	var runs []pollRun
	for id, data := range units {
		var rows [][]json.RawMessage
		if string(data) == "null" || json.Unmarshal(data, &rows) != nil {
			return nil
		}
		for _, values := range rows {
			r := pollRun{unit: id}
			if !r.decode(values) {
				return nil
			}
			runs = append(runs, r)
		}
	}
	slices.SortFunc(runs, func(a, b pollRun) int { return frameOrder(a.FrameRange, b.FrameRange) })
	return runs
}

type sampleSpan struct{ start, end int64 }

func frameText(job map[string]any, parts map[string]any) ([]sampleSpan, bool) {
	if job["state"] != "committed" || job["recovery_state"] != nil && job["recovery_state"] != "recovered" || heldwire.Flag(job, "shadow") || heldwire.Flag(job, "source_alias") || heldwire.Flag(job, "source_alias_of") {
		return nil, false
	}
	for _, key := range []string{"speech_redrive", "terminal_disposition", "silence_disposition"} {
		if intent, ok := job[key].(map[string]any); ok && intent["state"] != "completed" && intent["state"] != "failed_held" {
			return nil, false
		}
	}
	result := pollValue[map[string]any](job["result"])
	switch result["outcome"] {
	case "silence", "no_recoverable_speech":
		return nil, true
	case "success":
		return frameParts(parts, result["result_uri"])
	default:
		return nil, false
	}
}

func frameParts(parts map[string]any, uri any) ([]sampleSpan, bool) {
	count := pollValue[int64](pollValue[map[string]any](parts["0"])["of"])
	if count < 1 || count > 128 {
		return nil, false
	}
	var out []sampleSpan
	for i := range count {
		part := pollValue[map[string]any](parts[strconv.FormatInt(i, 10)])
		flat, ok := part["spans"].([]any)
		if !ok || part["of"] != count || part["uri"] != uri || len(flat)%2 != 0 || len(flat) > 2048 {
			return nil, false
		}
		for j := 0; j < len(flat); j += 2 {
			a, aok := flat[j].(int64)
			b, bok := flat[j+1].(int64)
			if !aok || !bok || a < 0 || a >= b {
				return nil, false
			}
			out = append(out, sampleSpan{a, b})
		}
	}
	slices.SortFunc(out, func(a, b sampleSpan) int { return cmp.Compare(a.start, b.start) })
	return out, true
}

func sameCapture(a, b synchttp.FrameRange) bool { return a.Root == b.Root && a.Epoch == b.Epoch }

// Reject the entire verdict if a frame lies outside the evidence or is
// assigned to multiple units, including units with no settled transcript.
func coveredRuns(runs []pollRun, claims []synchttp.FrameRange) bool {
	for i, r := range runs {
		if i > 0 && sameCapture(r.FrameRange, runs[i-1].FrameRange) && runs[i-1].End > r.Start {
			return false
		}
		end := r.Start
		for _, claim := range claims {
			if sameCapture(r.FrameRange, claim) && claim.Start <= end {
				end = max(end, claim.End)
			}
		}
		if end < r.End {
			return false
		}
	}
	return true
}

func (r *pollRun) project(out []synchttp.FrameRange, spans []sampleSpan) []synchttp.FrameRange {
	cursor := r.Start
	add := func(end int64, status string) {
		if end <= cursor {
			return
		}
		n := len(out)
		if n > 0 && sameCapture(r.FrameRange, out[n-1]) && out[n-1].End == cursor && out[n-1].Status == status {
			out[n-1].End = end
		} else {
			out = append(out, synchttp.FrameRange{Root: r.Root, Epoch: r.Epoch, Start: cursor, End: end, Status: status})
		}
		cursor = end
	}
	for _, s := range spans {
		if s.end <= r.sample {
			continue
		}
		first := max(0, s.start-r.sample) / r.step
		if first >= r.End-r.Start {
			break
		}
		last := min(r.End-r.Start, 1+(s.end-r.sample-1)/r.step)
		add(r.Start+first, "empty")
		add(r.Start+last, "text")
	}
	add(r.End, "empty")
	return out
}

func completedFrames(row map[string]any, jobs []map[string]any) *[]synchttp.FrameRange {
	claims := frameClaims(pollValue[string](row["repair_lineage"]))
	runs := frameRuns(pollValue[string](row["frame_outcome_runs_v1"]))
	if len(claims) == 0 || len(runs) == 0 {
		return nil
	}
	out := []synchttp.FrameRange{}
	if !coveredRuns(runs, claims) {
		return &out
	}
	records := pollValue[map[string]any](row["frame_outcome_text_v1"])
	settled := map[string][]sampleSpan{}
	for _, job := range jobs {
		id := pollValue[string](job["segment_id"])
		if spans, ok := frameText(job, pollValue[map[string]any](records[id])); ok {
			settled[id] = spans
		}
	}
	for _, r := range runs {
		if spans, ok := settled[r.unit]; ok {
			out = r.project(out, spans)
		}
		if len(out) > 4096 {
			return nil
		}
	}
	return &out
}

func (r *pollRun) decode(values []json.RawMessage) bool {
	if len(values) != 6 {
		return false
	}
	for i, dst := range []any{&r.Root, &r.Epoch, &r.Start, &r.End, &r.sample, &r.step} {
		if string(values[i]) == "null" || json.Unmarshal(values[i], dst) != nil {
			return false
		}
	}
	if r.Root == "" || r.Epoch < 0 || r.Start < 0 || r.End <= r.Start || r.sample < 0 || r.step <= 0 {
		return false
	}
	return true
}

func (p *pollReader) attachFrames(ctx context.Context, c apix.Call, view bool, result *synchttp.Result) {
	if result == nil || p.frames == nil {
		return
	}
	if view && result.Outcomes != nil && !p.frames(ctx, c) {
		result.Outcomes = nil
	}
	if p.frameRow != nil && p.frames(ctx, c) {
		if ranges := completedFrames(p.frameRow, p.frameJobs); ranges != nil {
			result.Outcomes = ranges
		}
	}
}
