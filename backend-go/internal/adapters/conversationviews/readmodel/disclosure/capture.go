package disclosure

import (
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// CaptureResult describes one application of the capture list's stored line ranges.
type CaptureResult struct {
	Ranged, Changed, Malformed, ClaimKept bool
}

// CaptureList applies stored line ranges before preparation derives any presentation fields.
// Decode from the original fields, including any multipart manifest, only when needed.
func CaptureList(row map[string]any, decode func() readmodel.Transcript) (map[string]any, readmodel.Transcript, CaptureResult) {
	cuts, valid := captureCuts(row)
	if valid && len(cuts.removed) == 0 {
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
	origin, ok := captureOrigin(row["started_at"])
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

// Like cut, place lines only against the recording's stored datetime.
func captureOrigin(value any) (time.Time, bool) {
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

// A card named by either range field cannot protect its own time. Only another
// card's valid claim on this recording contributes to the union of held time.
func captureCuts(row map[string]any) (claims, bool) {
	var c claims
	removed := map[string]bool{}
	for _, key := range []string{"deleted_spans", "send_blocked_spans"} {
		items, ok := field(row, key, []any{}).([]any)
		if !ok {
			return c, false
		}
		for _, item := range items {
			if c.remove(item) != nil {
				return c, false
			}
			removed[as[string](as[map[string]any](item)["conversation_id"])] = true
		}
	}
	if len(c.removed) == 0 {
		return c, true
	}
	for _, item := range as[[]any](row["claims"]) {
		claim := as[map[string]any](item)
		id, ok := validID(claim["conversation_id"])
		if w, err := claimWindow(claim); ok && !removed[id] && err == nil {
			c.allowed = append(c.allowed, w)
		}
	}
	return c, true
}

func (c *claims) captureLines(origin time.Time, lines []any) ([]any, bool) {
	first := slices.MinFunc(c.removed, func(a, b window) int { return a.start.Compare(b.start) })
	last := slices.MaxFunc(c.removed, func(a, b window) int { return a.end.Compare(b.end) })
	owned := c.owned(window{first.start, last.end})
	out := make([]any, 0, len(lines))
	claimed := false
	for _, line := range lines {
		at, ok := lineOffsets(line)
		if !ok || at.start < 0 || at.start >= at.end {
			continue
		}
		keep, held := c.captureLine(origin, at, owned)
		if keep {
			claimed = claimed || held
			out = append(out, map[string]any(pick(as[map[string]any](line),
				"id", "start", "end", "text", "speaker", "is_user", "translations")))
		}
	}
	return out, claimed
}

// Every intersection must be covered in full. A line can cross several cuts.
func (c *claims) captureLine(origin time.Time, at offsets, owned []window) (keep, held bool) {
	for _, cut := range c.removed {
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
