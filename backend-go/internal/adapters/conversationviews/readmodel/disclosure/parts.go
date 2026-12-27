package disclosure

import (
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// A repeated merge stores flat leaves. Only the leaf's own chain, including
// its immediate parent, can explain a redirect. Siblings cannot.
type part struct {
	window
	chain []string
}

type parts struct {
	candidates []part
	protected  []window
}

func (c *Cards) hide(reason string, count int) {
	if c.Hidden != nil {
		c.Hidden(reason, count)
	}
}

func sourceIDs(raw any) (map[string]bool, bool) {
	list, ok := raw.([]any)
	ids := map[string]bool{}
	for _, v := range list {
		id, valid := validID(v)
		if !valid {
			return nil, false
		}
		ids[id] = true
	}
	return ids, ok
}

func detailsOf(merge map[string]any) ([]any, map[string]bool, string) {
	ids, ok := sourceIDs(merge["source_conversation_ids"])
	earlier, valid := sourceIDs(field(merge, "earlier_source_ids", []any{}))
	details := as[[]any](merge["source_details"])
	if !ok || !valid || len(ids) == 0 || len(details) == 0 {
		return nil, nil, "unknown_kind"
	}
	seen := map[string]bool{}
	typed := false
	for _, v := range details {
		detail, isMap := v.(map[string]any)
		if !isMap {
			return nil, nil, "unknown_kind"
		}
		_, present := detail["speech"]
		typed = typed || present
		seen[as[string](detail["id"])] = true
	}
	if !typed {
		return nil, nil, ""
	}
	if len(seen) != len(details) || !maps.Equal(ids, seen) {
		return nil, nil, "unknown_kind"
	}
	maps.Copy(ids, earlier)
	return details, ids, ""
}

func spanOf(fields map[string]any) (window, string) {
	span, ok := bounds(fields)
	if !ok {
		return window{}, "missing_span"
	}
	if !span.start.Before(span.end) {
		return window{}, "invalid_span"
	}
	return span, ""
}

func origin(leaf map[string]any, parent string, known map[string]bool) []string {
	via, ok := field(leaf, "via", []any{}).([]any)
	id := as[string](leaf["id"])
	if !ok || !known[id] {
		return nil
	}
	chain := []string{id}
	for _, item := range via {
		key := as[string](item)
		if !known[key] {
			return nil
		}
		chain = append(chain, key)
	}
	return append(chain, parent)
}

// Validate every leaf, even those whose kind cannot add speech. Without a
// location for one of them we cannot rule out an overlap with any sibling.
func (p *parts) collect(c *Cards, details []any, known map[string]bool, card window, recording []window) string {
	for _, raw := range details {
		detail := as[map[string]any](raw)
		leaves, ok := detail["speech"].([]any)
		if !ok {
			leaves = []any{detail}
		}
		if len(leaves) == 0 {
			return "unknown_kind"
		}
		for _, item := range leaves {
			if reason := p.addLeaf(c, item, as[string](detail["id"]), known, card, recording); reason != "" {
				return reason
			}
		}
	}
	return ""
}

func (p *parts) addLeaf(c *Cards, item any, parent string, known map[string]bool, card window, recording []window) string {
	leaf, isMap := item.(map[string]any)
	if !isMap {
		return "unknown_kind"
	}
	w, reason := spanOf(leaf)
	if reason != "" {
		return reason
	}
	if w.start.Before(card.start) || w.end.After(card.end) {
		return "outside_card"
	}
	chain := origin(leaf, parent, known)
	if chain == nil {
		return "invalid_origin"
	}
	switch leaf["speech"] {
	case "ordinary":
		p.candidates = append(p.candidates, part{w, chain})
	case "v3":
		p.protect(w, recording)
	default:
		c.hide("unknown_kind", 1)
		p.protected = append(p.protected, w)
	}
	return ""
}

// Only time already claimed by the card can safely overlap a v3 leaf.
func (p *parts) protect(w window, recording []window) {
	for _, r := range recording {
		if !r.start.Before(w.end) {
			break
		}
		if r.start.After(w.start) {
			p.protected = append(p.protected, window{w.start, r.start})
		}
		if r.end.After(w.start) {
			w.start = r.end
		}
		if !w.start.Before(w.end) {
			return
		}
	}
	p.protected = append(p.protected, w)
}

// ordinary follows media_disclosure._ordinary_windows for a single card.
// No additional reads are needed for untyped history or invalid metadata.
func (c *Cards) ordinary(row readmodel.Row, merge map[string]any, cl *claims) error {
	details, known, reason := detailsOf(merge)
	if reason != "" {
		c.hide(reason, 1)
		return nil
	}
	if len(details) == 0 {
		return nil
	}
	if _, ok := validID(row["merge_target_job_id"]); !ok {
		c.hide("unknown_kind", len(details))
		return nil
	}
	card, reason := spanOf(row)
	if reason != "" {
		c.hide(reason, 1)
		return nil
	}
	var p parts
	recording := slices.Clone(cl.allowed)
	slices.SortFunc(recording, func(a, b window) int { return a.start.Compare(b.start) })
	if reason = p.collect(c, details, known, card, recording); reason != "" {
		c.hide(reason, 1)
		return nil
	}
	if len(p.candidates) == 0 {
		return nil
	}
	return c.verifyParts(as[string](row["id"]), p, cl)
}
