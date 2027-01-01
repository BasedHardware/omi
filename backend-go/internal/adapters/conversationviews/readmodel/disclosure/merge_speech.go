package disclosure

import (
	"maps"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

const mergeLimit = 500

type leaf struct {
	span     window
	chain    []string // leaf first, direct source last
	ordinary bool
}

func metadata(row readmodel.Row) map[string]any {
	return as[map[string]any](as[map[string]any](row["external_data"])["merge_metadata"])
}

// Mixed identifies typed manual merges even when their proof is incomplete.
// Invalid proof must never select the legacy whole-card fast path.
func Mixed(row readmodel.Row) bool {
	if !truthy(row["v3_recording_ids"]) {
		return false
	}
	for _, detail := range as[[]any](metadata(row)["source_details"]) {
		if _, ok := as[map[string]any](detail)["speech"]; ok {
			return true
		}
	}
	return false
}

func mergeID(v any) string {
	id, ok := validID(v)
	if !ok || strings.TrimSpace(id) == "" {
		return ""
	}
	return id
}

func mergeTime(v any) (time.Time, bool) {
	if t, ok := v.(time.Time); ok {
		return t.UTC().Truncate(time.Microsecond), true
	}
	s := as[string](v)
	if len(s) < 16 || !strings.HasSuffix(s, "Z") && !strings.ContainsAny(s[11:], "+-") {
		return time.Time{}, false
	}
	return isoFormat(s)
}

func mergeBounds(row readmodel.Row, parent window) (window, bool) {
	a, okA := mergeTime(row["started_at"])
	b, okB := mergeTime(row["finished_at"])
	return window{a, b}, okA && okB && a.Before(b) && (parent == (window{}) || !a.Before(parent.start) && !b.After(parent.end))
}

func originIDs(m map[string]any) ([]any, []any, bool) {
	direct, ok := m["source_conversation_ids"].([]any)
	earlier, valid := field(m, "earlier_source_ids", []any{}).([]any)
	return direct, earlier, ok && valid && len(direct) > 0 && len(direct)+len(earlier) <= mergeLimit
}

// leaves validates the entire proof before loading any ordinary origin.
func leaves(row readmodel.Row) []leaf {
	m := metadata(row)
	clock, valid := mergeBounds(row, window{})
	direct, earlier, ok := originIDs(m)
	details := as[[]any](m["source_details"])
	if !ok || !valid || mergeID(row["merge_target_job_id"]) == "" || len(direct) < 2 || len(direct) > 100 || len(details) != len(direct) {
		return nil
	}
	prior, remaining := map[string]bool{}, map[string]bool{}
	for _, v := range earlier {
		prior[mergeID(v)] = true
	}
	for _, v := range direct {
		id := mergeID(v)
		if prior[id] {
			return nil
		}
		remaining[id] = true
	}
	target := mergeID(row["id"])
	if target == "" || prior[""] || remaining[""] || prior[target] || remaining[target] || len(prior)+len(remaining) != len(direct)+len(earlier) {
		return nil
	}
	tree := mergeTree{prior: prior, remaining: remaining, seen: map[string]bool{}, parents: map[string]string{}}
	for _, raw := range details {
		if !tree.addDetail(as[map[string]any](raw), clock) {
			return nil
		}
	}
	for _, parent := range tree.parents {
		if tree.seen[parent] {
			return nil
		}
	}
	if !tree.recording && truthy(row["v3_recording_ids"]) {
		return nil
	}
	return tree.parts
}

type mergeTree struct {
	prior, remaining, seen map[string]bool
	parents                map[string]string
	parts                  []leaf
	recording              bool
}

func (t *mergeTree) addDetail(d map[string]any, clock window) bool {
	id := mergeID(d["id"])
	envelope, ok := mergeBounds(d, clock)
	via, list := field(d, "via", []any{}).([]any)
	if !ok || !t.remaining[id] || !list || len(via) != 0 {
		return false
	}
	delete(t.remaining, id)
	parts, nested := d["speech"].([]any)
	if !nested {
		parts = []any{d}
	}
	if len(parts) == 0 || len(t.parts)+len(parts) > mergeLimit {
		return false
	}
	for _, raw := range parts {
		part := as[map[string]any](raw)
		span, valid := mergeBounds(part, envelope)
		kind := as[string](part["speech"])
		chain := mergeChain(part, id, nested, t.prior)
		if !valid || kind != "v3" && kind != "ordinary" || !t.addChain(chain) {
			return false
		}
		t.recording = t.recording || kind == "v3"
		t.parts = append(t.parts, leaf{span, chain, kind == "ordinary"})
	}
	return true
}

func (t *mergeTree) addChain(chain []string) bool {
	if len(chain) == 0 || t.seen[chain[0]] {
		return false
	}
	t.seen[chain[0]] = true
	for i, key := range chain[:len(chain)-1] {
		if previous := t.parents[key]; previous != "" && previous != chain[i+1] {
			return false
		}
		t.parents[key] = chain[i+1]
	}
	return true
}

func mergeChain(part map[string]any, direct string, nested bool, earlier map[string]bool) []string {
	via, ok := field(part, "via", []any{}).([]any)
	if !ok || len(via) > mergeLimit {
		return nil
	}
	seen := map[string]bool{}
	var chain []string
	for _, v := range append([]any{part["id"]}, via...) {
		key := mergeID(v)
		if key == "" || seen[key] || nested && !earlier[key] {
			return nil
		}
		seen[key] = true
		chain = append(chain, key)
	}
	if nested {
		chain = append(chain, direct)
	}
	return chain
}

func union(windows []window) []window {
	sorted := slices.Clone(windows)
	slices.SortFunc(sorted, func(a, b window) int { return a.start.Compare(b.start) })
	var out []window
	for _, span := range sorted {
		if n := len(out); n > 0 && !span.start.After(out[n-1].end) {
			if span.end.After(out[n-1].end) {
				out[n-1].end = span.end
			}
		} else {
			out = append(out, span)
		}
	}
	return out
}

func subtract(ranges, protected []window) []window {
	for _, p := range protected {
		if !p.start.Before(p.end) {
			continue
		}
		var next []window
		for _, r := range ranges {
			if !r.overlaps(p) {
				next = append(next, r)
				continue
			}
			if r.start.Before(p.start) {
				next = append(next, window{r.start, p.start})
			}
			if r.end.After(p.end) {
				next = append(next, window{p.end, r.end})
			}
		}
		ranges = next
	}
	return ranges
}

func recordingWindows(claimed, barriers []window) []window {
	joined := union(claimed)
	for i, w := range joined {
		left, right := w.start.Add(-10*time.Millisecond), w.end.Add(10*time.Millisecond)
		for _, b := range barriers {
			if b.start.Before(w.start) && b.end.After(left) {
				left = b.end
				if left.After(w.start) {
					left = w.start
				}
			}
			if b.end.After(w.end) && b.start.Before(right) {
				right = b.start
				if right.Before(w.end) {
					right = w.end
				}
			}
		}
		joined[i] = window{left, right}
	}
	return joined
}

// Decimal formatting rounds the actual binary float like Python round(v, 6),
// including ties where multiplying by 1e6 first would lose precision.
func clockOffset(v float64) float64 {
	f, err := strconv.ParseFloat(strconv.FormatFloat(v, 'f', 6, 64), 64)
	if err != nil {
		return math.NaN()
	}
	return f
}

func fits(at offsets, length float64) bool {
	return at.start >= 0 && at.start < at.end && at.end <= length || 0 < at.start && at.start == at.end && at.end < length
}

func (c *claims) placed(row readmodel.Row, card window) readmodel.Row {
	lines, ok := row["transcript_segments"].([]any)
	if !ok {
		return row
	}
	kept := make([]any, 0, len(lines))
	for _, raw := range lines {
		line := as[map[string]any](raw)
		at, ok := lineOffsets(line)
		if !ok || !fits(at, math.Inf(1)) || line["audio_alignment"] == "unplaced" {
			continue
		}
		at = offsets{clockOffset(at.start), clockOffset(at.end)}
		if fits(at, seconds(card.start, card.end)) && slices.ContainsFunc(c.allowed, func(w window) bool {
			return seconds(card.start, w.start) <= at.start && at.end <= seconds(card.start, w.end)
		}) {
			copyLine := maps.Clone(line)
			if _, ok := line["start"].(float64); ok {
				copyLine["start"] = at.start
			}
			if _, ok := line["end"].(float64); ok {
				copyLine["end"] = at.end
			}
			kept = append(kept, copyLine)
		}
	}
	c.withheld = c.withheld || len(kept) != len(lines)
	out := maps.Clone(row)
	out["transcript_segments"] = kept
	return out
}
