package disclosure

import (
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// StandaloneRanges includes malformed lists. They must fail closed, even
// on a document recreated by a merge-set after its original was deleted.
func StandaloneRanges(row readmodel.Row) bool {
	if truthy(row["v3_recording_ids"]) {
		return false
	}
	for _, key := range []string{"deleted_spans", "send_blocked_spans"} {
		if raw, present := row[key]; present {
			if spans, ok := raw.([]any); !ok || len(spans) != 0 {
				return true
			}
		}
	}
	return false
}

// NeedsProjection identifies rows requiring decoded lines on readers
// that otherwise serve stored conversation fields directly.
func NeedsProjection(row readmodel.Row) bool { return Mixed(row) || StandaloneRanges(row) }

// standalone follows media_disclosure._standalone_view. Local claims
// protect only pending cuts. A deleted claimant removes its own interval.
func (c *Cards) standalone(row readmodel.Row, owner bool, load func() ([]any, error)) (readmodel.Row, bool, error) {
	if !StandaloneRanges(row) {
		return row, false, nil
	}
	w := &claims{others: map[string][]map[string]any{}}
	if err := w.localClaims(row); err != nil {
		return nil, false, err
	}
	if len(w.others) > 0 {
		if _, err := c.neighbours(w, owner, true); err != nil {
			return nil, false, err
		}
	}
	if len(w.removed) == 0 {
		return row, false, nil
	}
	c.removed[as[string](row["id"])] = true
	if load != nil {
		lines, err := load()
		if err != nil {
			return nil, false, err
		}
		row = maps.Clone(row)
		row["transcript_segments"] = lines
	}
	view, err := cut(row, w.removed, nil)
	if err != nil {
		return nil, false, err
	}
	if at, ok := row["updated_at"].(time.Time); ok {
		if w.latest.After(at) {
			at = w.latest
		}
		view["updated_at"] = at
	}
	if c.allowClaimedSources && !truthy(row["is_locked"]) {
		if row["status"] == "completed" && row["structured"] != nil {
			view["structured"] = row["structured"]
		}
		if owner {
			maps.Copy(view, pick(row, "user_overview", "user_corrections"))
		}
	}
	return view, true, nil
}
