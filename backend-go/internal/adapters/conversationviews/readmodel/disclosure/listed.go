package disclosure

import (
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// retells is media_disclosure._RETELLS: every other text a stored row has about the whole card.
func retells() []string {
	return []string{"apps_results", "plugins_results", "user_title", "user_overview", "user_corrections",
		"user_corrections_compressed", "live_summary", "client_processing"}
}

// NamesLines reports a card that names deleted lines by their ids.
func NamesLines(row readmodel.Row) bool {
	var own claims
	own.leaveOut(row[unmarked])
	return len(own.named) > 0
}

// Listed is media_disclosure.without_named_lines: a stored row less the deleted lines it names. It reads nothing, so a
// list can ask for each of its rows. undecoded: its lines could not be decoded, so nobody knows which it holds.
func Listed(row readmodel.Row, undecoded bool) readmodel.Row {
	var own claims
	own.leaveOut(row[unmarked])
	_, known := row["transcript_segments"].([]any)
	known = known && !undecoded
	var kept []any
	changed := !known && len(own.named) > 0
	if known {
		rest, named := own.without(row)
		kept, changed = as[[]any](rest["transcript_segments"]), named
	}
	reached, said := own.reachedIn(row, kept)
	if said {
		origin, ok := instant(row["started_at"])
		kept = plain(slices.DeleteFunc(slices.Clone(kept), func(line any) bool { return !ok || !spared(line, origin, own.removed, true) }))
	}
	if !changed && !reached {
		return row
	}
	rest := maps.Clone(row)
	maps.DeleteFunc(rest, func(field string, _ any) bool { return slices.Contains(retells(), field) })
	if known {
		rest["transcript_segments"] = kept
	}
	rest["structured"] = map[string]any{"title": "", "overview": ""}
	return rest
}

// reachedIn is media_disclosure._reaching over the times that the card itself names: whether one of them reaches the card
// or one of these lines, and whether it reaches a line. Of a line without a place only the card's time can tell.
func (c *claims) reachedIn(row readmodel.Row, lines []any) (card, line bool) {
	whole, timed := bounds(row)
	for _, gone := range c.removed {
		inside := !timed || whole.end.Before(whole.start) || whole.overlaps(gone)
		on := slices.ContainsFunc(lines, func(line any) bool {
			at, placed := lineOffsets(line)
			if placed = placed && !whole.start.IsZero(); !placed {
				return inside
			}
			left, right := seconds(whole.start, gone.start), seconds(whole.start, gone.end)
			edge := inside && at.start == at.end && (at.start == left || at.start == right)
			return min(at.start, at.end) < right && max(at.start, at.end) > left || edge
		})
		card, line = card || inside || on, line || on
	}
	return card, line
}
