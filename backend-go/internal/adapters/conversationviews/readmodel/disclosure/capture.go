package disclosure

import (
	"maps"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// CaptureResult describes one application of the capture list's stored line ranges.
type CaptureResult struct {
	Ranged, Changed, Malformed, ClaimKept bool
}

// CaptureList applies stored line ranges before preparation derives any presentation fields.
// Decode from the original fields, including any multipart manifest, only when needed.
func CaptureList(row map[string]any, decode func() readmodel.Transcript) (map[string]any, readmodel.Transcript, CaptureResult) {
	cuts, valid := captureCuts(row)
	if valid && cuts.empty() {
		return row, decode(), CaptureResult{}
	}
	out := pick(row, "id", "recording", "created_at", "updated_at", "started_at", "finished_at",
		"recorded_start", "recorded_end", "arrival_at", "clock", "capture_timezone", "capture_time_trust",
		"status", "visibility", "source", "language", "kind", "discarded", "tile_state", "home_step",
		"starred", "folder_id", "is_locked", "data_protection_level", "client_device_id", "client_platform",
		"private_cloud_sync_enabled", "processing_state", "processing_conversation_id", "capture_group")
	out["structured"] = map[string]any{}
	if title := as[string](row["user_title"]); strings.TrimSpace(title) != "" {
		out["user_title"] = title // rowprep.ApplyUserTitle fills structured.title.
	}
	result := CaptureResult{Ranged: true}
	origin, ok := captureInstant(row["started_at"])
	if !valid || !ok {
		result.Malformed, result.Changed = true, true
		if !ok {
			out["started_at"] = nil
		}
		return out, readmodel.Transcript{Outcome: "empty"}, result
	}
	t := decode()
	lines, kept := cuts.captureLines(origin, t.Segments)
	result.ClaimKept = kept
	result.Changed = captureFieldsChanged(row, out, t.Segments, lines)
	// The projected lines carry no grouping sidecars bound to part-local indexes.
	t.Segments, t.PartEnds = lines, nil
	return out, t, result
}

// Like cut, place lines and bounds only against stored datetimes or RFC3339 strings, never bare numbers.
func captureInstant(value any) (time.Time, bool) {
	switch value.(type) {
	case time.Time, string:
		return instant(value)
	default:
		return time.Time{}, false
	}
}

func captureFieldsChanged(row, out map[string]any, original, lines []any) bool {
	if len(original) != len(lines) {
		return true
	}
	for i, line := range lines {
		if len(as[map[string]any](line)) != len(as[map[string]any](original[i])) {
			return true
		}
	}
	for key := range row {
		switch key {
		case "claims", "deleted_spans", "send_blocked_spans", "transcript_segments":
			continue
		case "structured":
			for name, value := range as[map[string]any](row[key]) {
				if truthy(value) && (name != "title" || value != out["user_title"]) {
					return true
				}
			}
		default:
			if _, ok := out[key]; !ok {
				return true
			}
		}
	}
	return false
}

type captureRanges struct {
	applied []window
	waiting []window
	allowed claims
}

func (r *captureRanges) empty() bool { return len(r.applied) == 0 && len(r.waiting) == 0 }

// Point spans (start == end) cover [start, start+1µs); reversed, numeric, or missing bounds fail closed.
func captureSpan(item any) (window, string, bool) {
	span, ok := item.(map[string]any)
	if !ok {
		return window{}, "", false
	}
	a, okA := captureInstant(span["start"])
	b, okB := captureInstant(span["end"])
	if !okA || !okB || b.Before(a) {
		return window{}, "", false
	}
	if b.Equal(a) {
		b = a.Add(time.Microsecond)
	}
	return window{a, b}, as[string](span["conversation_id"]), true
}

// Applied deleted_spans are never overridden by live claims; only waiting
// send_blocked_spans can be kept by another card's valid claim on this recording.
func captureCuts(row map[string]any) (captureRanges, bool) {
	var r captureRanges
	removed := map[string]bool{}
	for _, spec := range []struct {
		key string
		dst *[]window
	}{
		{"deleted_spans", &r.applied},
		{"send_blocked_spans", &r.waiting},
	} {
		items, ok := field(row, spec.key, []any{}).([]any)
		if !ok {
			return r, false
		}
		for _, item := range items {
			w, cid, valid := captureSpan(item)
			if !valid {
				return r, false
			}
			*spec.dst = append(*spec.dst, w)
			removed[cid] = true
		}
	}
	if len(r.waiting) == 0 {
		return r, true
	}
	for _, item := range as[[]any](row["claims"]) {
		claim := as[map[string]any](item)
		id, ok := validID(claim["conversation_id"])
		a, okA := captureInstant(claim["start"])
		b, okB := captureInstant(claim["end"])
		if ok && !removed[id] && okA && okB && !b.Before(a) {
			r.allowed.allowed = append(r.allowed.allowed, window{a, b})
		}
	}
	return r, true
}

func (r *captureRanges) captureLines(origin time.Time, lines []any) ([]any, bool) {
	var owned []window
	if len(r.waiting) > 0 {
		first := slices.MinFunc(r.waiting, func(a, b window) int { return a.start.Compare(b.start) })
		last := slices.MaxFunc(r.waiting, func(a, b window) int { return a.end.Compare(b.end) })
		owned = r.allowed.owned(window{first.start, last.end})
	}
	out := make([]any, 0, len(lines))
	claimed := false
	for _, line := range lines {
		seg := as[map[string]any](line)
		if as[string](seg["audio_alignment"]) == "unplaced" {
			continue
		}
		at, ok := lineOffsets(line)
		if !ok || at.start < 0 || at.start >= at.end {
			continue
		}
		keep, held := r.captureLine(origin, at, owned)
		if keep {
			claimed = claimed || held
			out = append(out, map[string]any(pick(seg,
				"id", "start", "end", "text", "speaker", "is_user", "translations")))
		}
	}
	return out, claimed
}

// Applied cuts always drop overlapping lines. Waiting cuts drop unless every
// intersection is covered in full by another card's live claims.
func (r *captureRanges) captureLine(origin time.Time, at offsets, owned []window) (keep, held bool) {
	for _, cut := range r.applied {
		if max(at.start, seconds(origin, cut.start)) < min(at.end, seconds(origin, cut.end)) {
			return false, false
		}
	}
	for _, cut := range r.waiting {
		start, end := max(at.start, seconds(origin, cut.start)), min(at.end, seconds(origin, cut.end))
		if start >= end {
			continue
		}
		if !slices.ContainsFunc(owned, func(w window) bool {
			return seconds(origin, w.start) <= start && end <= seconds(origin, w.end)
		}) {
			return false, false
		}
		held = true
	}
	return true, held
}

// WholeRecording mirrors disclose(capture=True). A reduced transcript cannot
// authorize disclosing the existence of the original recording.
func WholeRecording(row map[string]any, deleted func([]string) (docstore.DeletedSet, error)) (bool, error) {
	cuts, ok := captureCuts(row)
	if !ok || playback.Withdrawn(row) || len(cuts.applied) > 0 {
		return false, nil
	}
	if !truthy(row["recording"]) && !truthy(row["claims"]) {
		return cuts.empty(), nil
	}
	items, ok := field(row, "claims", []any{}).([]any)
	if !ok {
		return false, nil
	}
	ids, live, ok := collectWholeRecordingClaims(items, len(cuts.waiting) > 0)
	if !ok {
		return false, nil
	}
	markers, err := deleted(ids)
	if err != nil {
		return false, err
	}
	for _, id := range ids {
		if gone, checked := markers[id]; !checked || gone {
			return false, nil
		}
	}
	for _, w := range cuts.waiting {
		if covered := live.owned(w); len(covered) != 1 || !covered[0].start.Equal(w.start) || !covered[0].end.Equal(w.end) {
			return false, nil
		}
	}
	return true, nil
}

func collectWholeRecordingClaims(items []any, needWindows bool) ([]string, claims, bool) {
	ids := make([]string, 0, len(items))
	var live claims
	for _, item := range items {
		claim := as[map[string]any](item)
		id, ok := validID(claim["conversation_id"])
		if !ok {
			return nil, claims{}, false
		}
		ids = append(ids, id)
		if needWindows && claim["start"] != nil && claim["end"] != nil {
			w, windowErr := claimWindow(claim)
			if windowErr != nil {
				return nil, claims{}, false
			}
			live.allowed = append(live.allowed, w)
		}
	}
	return ids, live, true
}

// CaptureMarkers applies a claimant's deletion even before its recording has
// been rewritten. Never let a marked claim protect a pending cut.
func CaptureMarkers(row map[string]any, read Reader) (map[string]any, error) {
	claims := as[[]any](row["claims"])
	if len(claims) == 0 {
		return row, nil
	}
	ids, _, valid := collectWholeRecordingClaims(claims, false)
	if !valid {
		return nil, ErrHidden
	}
	ids = slices.Compact(slices.Sorted(slices.Values(ids)))
	found, err := read.GetMany(markers, ids)
	if err != nil {
		return nil, unread(err)
	}
	if len(found) != len(ids) {
		return nil, ErrUnread
	}
	gone := map[string]bool{}
	for i, snap := range found {
		if snap.Exists {
			gone[ids[i]] = true
		}
	}
	if len(gone) == 0 {
		return row, nil
	}
	out := maps.Clone(row)
	cuts, ok := field(row, "deleted_spans", []any{}).([]any)
	if !ok {
		return row, nil
	} // CaptureList will suppress malformed ranges.
	cuts = slices.Clone(cuts)
	for _, item := range claims {
		if gone[as[string](as[map[string]any](item)["conversation_id"])] {
			cuts = append(cuts, item)
		}
	}
	out["deleted_spans"] = cuts
	return out, nil
}
