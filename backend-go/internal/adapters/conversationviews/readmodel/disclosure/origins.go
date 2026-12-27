package disclosure

import (
	"maps"
	"slices"
)

// Fetch once per distinct origin, observing both revisions for a later cut.
func (c *Cards) origins(candidates []part, cl *claims) (map[string]source, error) {
	unique := map[string]bool{}
	for _, p := range candidates {
		for _, id := range p.chain {
			unique[id] = true
		}
	}
	ids := slices.Sorted(maps.Keys(unique))
	rows, err := c.read.GetMasked(conversations, ids, sourceFields())
	if err != nil {
		return nil, unread(err)
	}
	marks, err := c.read.GetMasked(markers, ids, []string{"sync_merged_into"})
	if err != nil {
		return nil, unread(err)
	}
	if len(rows) != len(ids) || len(marks) != len(ids) {
		return nil, ErrUnread
	}
	out := make(map[string]source, len(ids))
	for i, id := range ids {
		src := source{marked: marks[i].Exists}
		if rows[i].Exists {
			src.fields = rows[i].Fields
			if src.fields == nil {
				src.fields = map[string]any{}
			}
			cl.observe(rows[i].UpdateTime)
		}
		if src.marked {
			src.redirect = as[string](marks[i].Fields["sync_merged_into"])
			cl.observe(marks[i].UpdateTime)
		}
		out[id] = src
	}
	return out, nil
}

func (c *Cards) checkPart(cid string, p part, origins map[string]source, holdClear bool) (string, error) {
	kept := func(id string) bool { return id != "" && (id == cid || slices.Contains(p.chain, id)) }
	for _, id := range p.chain {
		src := origins[id]
		if src.marked && !kept(src.redirect) {
			return "source_deleted", nil
		}
	}
	if !holdClear {
		return "legal_hold", nil
	}
	present := false
	for _, id := range p.chain {
		src := origins[id].fields
		if src == nil {
			continue
		}
		unavailable, err := c.unavailable(src, kept)
		if err != nil {
			return "", err
		}
		if unavailable {
			return "source_unavailable", nil
		}
		present = present || !truthy(src["deleted"])
	}
	if present {
		return "source_present", nil
	}
	return "", nil
}

func (c *Cards) unavailable(src map[string]any, kept func(string) bool) (bool, error) {
	if truthy(src["v3_audio_erased"]) || truthy(src["v3_audio_purge_pending"]) || truthy(src["is_locked"]) {
		return true, nil
	}
	allowed, err := c.pairingAllows(src)
	target, valid := validID(src["sync_merged_into"])
	return !allowed || truthy(src["deleted_spans"]) || truthy(src["deleted"]) && (!valid || !kept(target)), err
}

// A marker cuts even existing recording text. Temporary blocks stop only
// overlapping grants, including a wider sibling seen before the blocked part.
func (c *Cards) verifyParts(cid string, p parts, cl *claims) error {
	holdClear, err := c.read.HoldClear()
	if err != nil {
		return unread(err)
	}
	origins, err := c.origins(p.candidates, cl)
	if err != nil {
		return err
	}
	blocked := slices.Clone(cl.unavailable)
	var eligible []window
	for _, candidate := range p.candidates {
		reason, checkErr := c.checkPart(cid, candidate, origins, holdClear)
		if checkErr != nil {
			return checkErr
		}
		switch reason {
		case "":
			eligible = append(eligible, candidate.window)
			continue
		case "source_deleted":
			cl.removed = append(cl.removed, candidate.window)
		case "source_unavailable", "source_present":
			blocked = append(blocked, candidate.window)
		}
		c.hide(reason, 1)
	}
	for _, w := range eligible {
		if reason := cl.refusal(w, blocked, p.protected); reason != "" {
			c.hide(reason, 1)
			continue
		}
		cl.allowed = append(cl.allowed, w)
		cl.reach = append(cl.reach, w)
	}
	return nil
}

func (c *claims) refusal(w window, blocked, protected []window) string {
	switch {
	case slices.ContainsFunc(c.removed, w.overlaps):
		return "deleted_time"
	case slices.ContainsFunc(blocked, w.overlaps):
		return "unavailable"
	case slices.ContainsFunc(protected, w.overlaps):
		return "v3_overlap"
	}
	for _, group := range c.others {
		for _, claim := range group {
			if touches(claim, w) {
				return "neighbour_claim"
			}
		}
	}
	if c.uncertain {
		return "uncertain_recording"
	}
	return ""
}
