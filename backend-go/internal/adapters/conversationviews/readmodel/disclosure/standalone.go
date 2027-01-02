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
	view, err := standaloneLines(row, w.removed, load)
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
			maps.Copy(view, pick(row, "user_overview", "user_corrections", "user_title", "has_photos"))
			c.keepPhotos(as[string](row["id"]), row, view, w.removed)
		}
	}
	return view, true, nil
}

func standaloneLines(row readmodel.Row, cuts []window, load func() ([]any, error)) (readmodel.Row, error) {
	locked := truthy(row["is_locked"])
	if locked && load == nil && len(as[[]any](row["transcript_segments"])) == 0 {
		// Locked multipart speech is intentionally unavailable.
		return Blank(row), nil
	}
	if load != nil {
		lines, err := load()
		if err != nil {
			return nil, err
		}
		row = maps.Clone(row)
		row["transcript_segments"] = lines
	}
	view, err := cut(row, cuts, nil)
	if err != nil {
		return nil, err
	}
	if locked {
		view = Blank(row)
	}
	return view, nil
}

// Blank mirrors visible_cards.blank. Retain state without any stored text.
func Blank(row readmodel.Row) readmodel.Row {
	view := pick(row, "id", "created_at", "started_at", "finished_at", "status", "source",
		"visibility", "discarded", "tile_state", "home_step", "v3_derived", "updated_at", "is_locked")
	view["structured"] = map[string]any{"title": "", "overview": ""}
	view["transcript_segments"] = []any{}
	return view
}

func (c *Cards) keepPhotos(id string, row, view readmodel.Row, cuts []window) {
	if truthy(row["has_photos"]) {
		if c.photoCuts == nil {
			c.photoCuts = make(map[string][]window)
		}
		c.photoCuts[id] = cuts
	}
	if raw, ok := row["photos"]; ok {
		photos := []any{}
		for _, photo := range as[[]any](raw) {
			at, valid := captureInstant(as[map[string]any](photo)["created_at"])
			if valid && outsideCuts(at, cuts) {
				photos = append(photos, photo)
			}
		}
		view["photos"] = photos
	}
}

// PhotoFilter applies the same intervals to photos fetched after projection.
func (c *Cards) PhotoFilter(id string) func(time.Time) bool {
	cuts := c.photoCuts[id]
	if len(cuts) == 0 {
		return nil
	}
	return func(at time.Time) bool { return outsideCuts(at, cuts) }
}

func outsideCuts(at time.Time, cuts []window) bool {
	for _, cut := range cuts {
		if !at.Before(cut.start) && at.Before(cut.end) {
			return false
		}
	}
	return !at.IsZero()
}
