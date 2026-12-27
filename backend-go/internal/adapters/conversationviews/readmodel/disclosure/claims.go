package disclosure

import (
	"maps"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// window is a stretch of wall-clock time; a one-instant claim has start == end.
type window struct{ start, end time.Time }

func (w window) overlaps(o window) bool { return w.start.Before(o.end) && w.end.After(o.start) }

func (w window) equal(o window) bool { return w.start.Equal(o.start) && w.end.Equal(o.end) }

// interval is media_disclosure._interval: a span with two readable ends in order.
func interval(start, end any) (window, error) {
	a, okA := instant(start)
	b, okB := instant(end)
	if !okA || !okB || !a.Before(b) {
		return window{}, ErrHidden
	}
	return window{a, b}, nil
}

// claimWindow is _claim_window: the planner claims a recording that added one single-instant
// word with start == end.
func claimWindow(claim map[string]any) (window, error) {
	a, okA := instant(claim["start"])
	b, okB := instant(claim["end"])
	if okA && okB && a.Equal(b) {
		return window{a, a}, nil
	}
	return interval(claim["start"], claim["end"])
}

// claims is what a card's recordings say about its time.
type claims struct {
	latest      time.Time                   // latest revision behind this view
	allowed     []window                    // the card's own claims, before adding live neighbours
	shared      []window                    // owner only
	unavailable []window                    // withheld recordings, distinct from deletions
	removed     []window                    // deleted time
	cleanOf     []any                       // the deletions the card's text was written again without
	clean       []window                    // their part of removed
	named       map[string]bool             // ids of deleted lines the card itself names
	times       []window                    // the deleted times that the card itself names, part of removed
	reach       []window                    // per recording, from its first claim of the card to its last
	others      map[string][]map[string]any // other cards' claims, by card
	elsewhere   []map[string]any            // other live cards' claims without readable bounds
	withheld    bool                        // a recording may no longer be shown
	uncertain   bool                        // a recording is gone, or does not name the card
}

func (c *claims) observe(at time.Time) {
	if at.After(c.latest) {
		c.latest = at.UTC().Truncate(time.Microsecond)
	}
}

// add reads one resolved recording: nil fields are a recording that is gone.
func (c *claims) add(cid string, src map[string]any, blocked, marked bool) error {
	if src == nil {
		c.uncertain = true
		return nil
	}
	c.observe(as[time.Time](src["updated_at"]))
	if blocked {
		return c.withhold(src, marked)
	}
	deleted, okDeleted := field(src, "deleted_spans", []any{}).([]any)
	stored, okClaims := field(src, "claims", []any{}).([]any)
	if !okDeleted || !okClaims {
		return ErrHidden
	}
	for _, item := range deleted {
		if err := c.remove(item); err != nil {
			return err
		}
		if id, ok := validID(as[map[string]any](item)["conversation_id"]); ok && slices.Contains(c.cleanOf, any(id)) {
			c.clean = append(c.clean, c.removed[len(c.removed)-1])
		}
	}
	var mine []window
	for _, item := range stored {
		claim, isMap := item.(map[string]any)
		claimant, ok := validID(claim["conversation_id"])
		if !isMap || !ok {
			return ErrHidden
		}
		if claimant != cid {
			c.others[claimant] = append(c.others[claimant], claim)
			continue
		}
		span, err := claimWindow(claim)
		if err != nil {
			return err
		}
		mine = append(mine, span)
	}
	if len(mine) == 0 {
		c.uncertain = true
		return nil
	}
	c.allowed = append(c.allowed, mine...)
	c.reach = append(c.reach, window{
		slices.MinFunc(mine, func(a, b window) int { return a.start.Compare(b.start) }).start,
		slices.MaxFunc(mine, func(a, b window) int { return a.end.Compare(b.end) }).end,
	})
	return nil
}

func (c *claims) withhold(src map[string]any, marked bool) error {
	// An unavailable recording can only be cut out by its own bounds.
	span, err := interval(src["started_at"], src["finished_at"])
	c.withheld = true
	if marked || truthy(src["deleted"]) || truthy(src["v3_audio_erased"]) || truthy(src["v3_audio_purge_pending"]) {
		c.removed = append(c.removed, span)
	} else {
		c.unavailable = append(c.unavailable, span)
	}
	return err
}

func (c *claims) remove(item any) error {
	span, ok := item.(map[string]any)
	if !ok {
		return ErrHidden
	}
	cut, err := interval(span["start"], span["end"])
	c.removed = append(c.removed, cut)
	return err
}

// leaveOut is _unmarked: the deleted lines the card itself names, by id, or the whole time of a named
// deletion when their words could not be read. A mark that says neither hides nothing: the living words
// must not go with it. Its time is a stored timestamp, never text, so that Python reads the same one.
func (c *claims) leaveOut(field any) {
	c.named = map[string]bool{}
	for _, item := range as[[]any](field) {
		mark, known := as[map[string]any](item), false
		for _, one := range as[[]any](mark["ids"]) {
			if id, ok := validID(one); ok {
				c.named[id], known = true, true
			}
		}
		_, whose := validID(mark["conversation_id"])
		start, okStart := mark["start"].(time.Time)
		end, okEnd := mark["end"].(time.Time)
		if cut, err := interval(start, end); !known && whose && okStart && okEnd && err == nil {
			c.removed, c.times = append(c.removed, cut), append(c.times, cut)
		}
	}
}

// names reports a deleted time that the card itself names.
func (c *claims) names(gone window) bool { return slices.ContainsFunc(c.times, gone.equal) }

// without is the card without the lines it names, and whether it stores one of them. Lines that were
// not read, or not decoded, could still hold a named one.
func (c *claims) without(row readmodel.Row) (readmodel.Row, bool) {
	stored, ok := row["transcript_segments"].([]any)
	if !ok {
		return row, len(c.named) > 0
	}
	kept := slices.DeleteFunc(slices.Clone(stored), func(line any) bool {
		return c.named[as[string](as[map[string]any](line)["id"])]
	})
	if len(kept) == len(stored) {
		return row, false
	}
	row = maps.Clone(row)
	row["transcript_segments"] = kept
	return row, true
}

// neighbour applies another card's claims. A deletion marker can precede the removal of its
// claims, so a marked card's time is deleted time. A line can straddle two live cards, which
// hides nothing from the person who owns both.
func (c *claims) neighbour(held []map[string]any, deleted, owner bool) error {
	for _, claim := range held {
		if deleted {
			if err := c.remove(claim); err != nil {
				return err
			}
			continue
		}
		if !owner || !truthy(claim["start"]) || !truthy(claim["end"]) {
			c.elsewhere = append(c.elsewhere, claim)
			continue
		}
		span, err := claimWindow(claim)
		if err != nil {
			return err
		}
		c.shared = append(c.shared, span)
	}
	return nil
}

// ownerText is _owner_text: a legacy card whose recordings do not name it keeps its text when
// nothing known was deleted from its time, and nothing else.
func (c *claims) ownerText(row readmodel.Row) (readmodel.Row, error) {
	if _, named := c.without(row); named {
		return nil, ErrHidden
	}
	if len(c.removed) > 0 {
		card, ok := bounds(row)
		if c.withheld || !ok || len(c.reaching(row, card)) > 0 {
			return nil, ErrHidden
		}
	}
	return pick(row, "id", "created_at", "started_at", "finished_at", "status", "source", "visibility",
		"discarded", "structured", "transcript_segments", "tile_state", "home_step", "v3_derived"), nil
}

// bounds are the card's own readable ends, in any order, as project_card compares them.
func bounds(row readmodel.Row) (window, bool) {
	start, okA := instant(row["started_at"])
	end, okB := instant(row["finished_at"])
	return window{start, end}, okA && okB
}

// reaching is _reaching: the deleted times that reach the card or a line of it.
func (c *claims) reaching(row readmodel.Row, card window) []window {
	return slices.DeleteFunc(slices.Clone(c.removed), func(w window) bool { return !reaches(row, card, w, c.names(w)) })
}

// project is _project: the row itself when its recordings vouch for all of it, else the lines
// inside the time that is still allowed.
func (c *claims) project(row readmodel.Row, owner bool) (readmodel.Row, bool, error) {
	card, ok := bounds(row)
	if len(c.allowed) == 0 || !ok || !card.start.Before(card.end) {
		return nil, false, ErrHidden
	}
	cuts := c.reaching(row, card)
	owned := joined(c.allowed, card)
	if len(owned) == 0 {
		return nil, false, ErrHidden
	}
	rest, named := c.without(row)
	if len(cuts) == 0 && !named && c.whole(row, card, owned) {
		return row, false, nil
	}
	cutOut := named || len(cuts) > 0
	reduced, err := cut(rest, cuts, owned, named || slices.ContainsFunc(cuts, c.names))
	if err == nil && c.retold(row, reduced, card, cuts) {
		reduced["structured"] = notes(row)
	}
	if err == nil && !owner && !cutOut {
		delete(reduced, "starred")
		delete(reduced, "folder_id")
	} else if err == nil {
		// A transient claim boundary must not outrank the complete card when the claim
		// catches up. A deletion must replace an already cached copy of the full card.
		if at, ok := instant(row["updated_at"]); ok {
			if cutOut && c.latest.After(at) {
				at = c.latest
			}
			reduced["updated_at"] = at
		}
	}
	return reduced, true, err
}

// retold reports a card whose title and summary were written again without the words of every cut
// that reaches it, with each stored line still shown.
func (c *claims) retold(row, reduced readmodel.Row, card window, cuts []window) bool {
	count := func(windows []window, w window) (n int) {
		for _, other := range windows {
			if other.equal(w) {
				n++
			}
		}
		return n
	}
	stored, ok := row["transcript_segments"].([]any)
	if !ok {
		return false
	}
	for _, w := range cuts {
		if count(cuts, w) != count(c.clean, w) {
			return false
		}
	}
	return len(as[[]any](reduced["transcript_segments"])) == len(stored) &&
		c.covers(card, joined(slices.Concat(c.allowed, c.clean), card))
}

// joined is _merged: the windows inside the card, as one where they touch. Ownership is continuous
// across touching claims; a gap is a boundary even when no stored word crosses it.
func joined(windows []window, card window) []window {
	sorted := slices.Clone(windows)
	slices.SortFunc(sorted, func(a, b window) int {
		if order := a.start.Compare(b.start); order != 0 {
			return order
		}
		return a.end.Compare(b.end)
	})
	var out []window
	for _, w := range sorted {
		if !w.start.Before(card.end) || !w.end.After(card.start) {
			continue
		}
		if w.start.Before(card.start) {
			w.start = card.start
		}
		if w.end.After(card.end) {
			w.end = card.end
		}
		if last := len(out) - 1; last >= 0 && !w.start.After(out[last].end) {
			if w.end.After(out[last].end) {
				out[last].end = w.end
			}
			continue
		}
		out = append(out, w)
	}
	return out
}

// whole reports a card its recordings cover from end to end with nothing withheld: only then may
// its title, summary and other stored derivatives be shown.
func (c *claims) whole(row readmodel.Row, card window, owned []window) bool {
	return c.covers(card, owned) && (noSpeech(row) || vouched(row["transcript_segments"], card, owned))
}

// covers reports windows that hold the card from end to end, with no recording withheld.
func (c *claims) covers(card window, owned []window) bool {
	if c.withheld || !owned[0].start.Equal(card.start) || !owned[len(owned)-1].end.Equal(card.end) {
		return false
	}
	for i := 1; i < len(owned); i++ {
		if !c.pause(window{owned[i-1].end, owned[i].start}) {
			return false
		}
	}
	// Joining across a pause needs a card no other conversation claims any part of.
	return len(owned) == 1 || !slices.ContainsFunc(c.elsewhere, func(claim map[string]any) bool { return touches(claim, card) })
}

// pause is _is_pause: each recording claims from its first line to its last, so the silence
// between two recordings has no claim. A hole inside one recording's claims is a boundary.
func (c *claims) pause(gap window) bool {
	before, after := false, false
	for _, r := range c.reach {
		if r.overlaps(gap) {
			return false
		}
		before = before || !r.end.After(gap.start)
		after = after || !r.start.Before(gap.end)
	}
	return before && after
}

func touches(claim map[string]any, card window) bool {
	start, okA := instant(claim["start"])
	end, okB := instant(claim["end"])
	return !okA || !okB || window{start, end}.overlaps(card)
}
