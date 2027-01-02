package disclosure

import (
	"maps"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// PrepareMixed batches a page's recording and ordinary dependencies. The hold
// is per owner. Origins keep their own locks, even on an owner page.
func (c *Cards) PrepareMixed(rows []readmodel.Row) error {
	recordings, origins := map[string]bool{}, map[string]bool{}
	for _, row := range rows {
		if !Mixed(row) || truthy(row["is_locked"]) {
			continue
		}
		for _, id := range recordingIDs(as[string](row["id"]), as[[]any](row["v3_recording_ids"])) {
			recordings[id] = true
		}
		for _, part := range leaves(row) {
			if part.ordinary {
				for _, id := range part.chain {
					origins[id] = true
				}
			}
		}
	}
	if err := c.load(slices.Sorted(maps.Keys(recordings))); err != nil {
		return err
	}
	return c.loadOrigins(origins, true)
}

func (c *Cards) loadOrigins(wanted map[string]bool, ordinary bool) error {
	if len(wanted) == 0 {
		return nil
	}
	if ordinary && !c.holdRead {
		allowed, err := c.read.HoldClear()
		if err != nil {
			return unread(err)
		}
		c.held, c.holdRead = !allowed, true
	}
	for id := range c.origins {
		delete(wanted, id)
	}
	ids := slices.Sorted(maps.Keys(wanted))
	for batch := range slices.Chunk(ids, 100) {
		if err := c.originBatch(batch); err != nil {
			return err
		}
	}
	return nil
}

func (c *Cards) originBatch(batch []string) error {
	rows, err := c.read.GetMasked(conversations, batch, sourceFields())
	if err != nil {
		return unread(err)
	}
	// A marker written by a merge names its successor. A boolean tombstone
	// cache cannot distinguish that transfer from an owner's deletion.
	marks, err := c.read.GetMasked(markers, batch, []string{"sync_merged_into"})
	if err != nil {
		return unread(err)
	}
	if len(rows) != len(batch) || len(marks) != len(batch) {
		return ErrUnread
	}
	for i, id := range batch {
		src := source{marked: marks[i].Exists, redirect: as[string](marks[i].Fields["sync_merged_into"])}
		if rows[i].Exists {
			src.fields = maps.Clone(rows[i].Fields)
			if src.fields == nil {
				src.fields = map[string]any{}
			}
			src.fields["updated_at"] = rows[i].UpdateTime
		}
		c.origins[id] = src
	}
	return nil
}

func unsafeOrigin(row map[string]any) bool {
	if playback.Withdrawn(row) {
		return true
	}
	for _, key := range []string{"recording", "v3_claims_transferred_to", "v3_recording_ids", "v3_derived", "is_locked"} {
		if truthy(row[key]) {
			return true
		}
	}
	for _, key := range []string{"claims", "deleted_spans", "send_blocked_spans"} {
		if list, ok := field(row, key, []any{}).([]any); !ok || len(list) != 0 {
			return true
		}
	}
	return false
}

func (c *Cards) kept(chain []string, target string) (bool, error) {
	for i, id := range chain {
		src := c.origins[id]
		row := src.fields

		later := func(to string) bool { return to == target || slices.Contains(chain[i+1:], to) }
		if c.held || src.marked && !later(src.redirect) {
			return false, nil
		}
		if row == nil {
			continue
		} // A cleared merge donor need no longer exist.
		if field(row, "id", id) != id || field(row, "owner_uid", c.owner) != c.owner || !truthy(row["deleted"]) ||
			!later(as[string](row["sync_merged_into"])) || unsafeOrigin(row) {
			return false, nil
		}
		if allowed, err := c.PairingAllows(row); err != nil || !allowed {
			return false, err
		}
	}
	return true, nil
}

func (c *Cards) ordinary(row readmodel.Row, w *claims) ([]window, error) {
	parts := leaves(row)
	if len(parts) == 0 {
		w.withheld = true
		return nil, nil
	}
	var recordings, barriers []window
	wanted := map[string]bool{}
	for _, p := range parts {
		if p.ordinary {
			barriers = append(barriers, p.span)
			for _, id := range p.chain {
				wanted[id] = true
			}
		} else {
			recordings = append(recordings, p.span)
		}
	}
	protected := subtract(recordings, w.allowed)
	barriers = append(barriers, protected...)
	barriers = append(barriers, w.removed...)
	var others []window
	for _, group := range w.others {
		for _, claim := range group {
			span, err := claimWindow(claim)
			if err != nil {
				return nil, err
			}
			others = append(others, span)
		}
	}
	w.allowed = recordingWindows(w.allowed, append(barriers, others...))
	if err := c.loadOrigins(wanted, true); err != nil {
		return nil, err
	}
	eligible, err := c.eligible(parts, as[string](row["id"]), w)
	if err != nil {
		return nil, err
	}
	// Check unavailable siblings before accepting even the first overlapping leaf.
	blocked := append(append(protected, others...), w.removed...)
	var allowed []window
	for _, span := range eligible {
		if slices.ContainsFunc(blocked, span.overlaps) {
			w.removed = append(w.removed, span)
			w.withheld = true
		} else {
			allowed = append(allowed, span)
		}
	}
	w.allowed = append(w.allowed, allowed...)
	w.reach = append(w.reach, allowed...)
	return subtract(allowed, w.removed), nil
}

func (c *Cards) eligible(parts []leaf, target string, w *claims) ([]window, error) {
	var eligible []window
	for _, p := range parts {
		if !p.ordinary {
			continue
		}
		for _, id := range p.chain {
			w.observe(as[time.Time](c.origins[id].fields["updated_at"]))
		}
		ok, err := c.kept(p.chain, target)
		if err != nil {
			return nil, err
		}
		if !ok {
			w.removed = append(w.removed, p.span)
			w.withheld = true
			continue
		}
		eligible = append(eligible, p.span)
	}
	return eligible, nil
}

// OrdinaryAudio returns only verified absolute target-file windows. The
// transcript may be absent or packed, so this does not require a visible line.
func (c *Cards) OrdinaryAudio(row readmodel.Row) [][2]time.Time {
	if !Mixed(row) || truthy(row["deleted"]) || truthy(row["is_locked"]) {
		return nil
	}
	if c.copyEvidence(row) != nil {
		return nil
	}
	w, err := c.mixedClaims(row, true)
	if err != nil {
		return nil
	}
	var result [][2]time.Time
	for _, span := range union(w.audio) {
		result = append(result, [2]time.Time{span.start, span.end})
	}
	return result
}

func (c *Cards) mixedClaims(row readmodel.Row, owner bool) (*claims, error) {
	cid, ok := validID(row["id"])
	ids := recordingIDs(cid, as[[]any](row["v3_recording_ids"]))
	if !ok || len(ids) == 0 || truthy(row["deleted"]) {
		return nil, ErrHidden
	}
	w, err := c.gather(cid, ids, owner, row)
	if err != nil {
		return nil, err
	}
	if w.uncertain {
		return nil, ErrHidden
	}
	w.audio, err = c.ordinary(row, w)
	if err != nil {
		return nil, err
	}
	if !owner {
		if err := c.sharedOrigins(row); err != nil {
			return nil, err
		}
	}
	return w, nil
}

// Visitors also require the manual origins themselves to remain shareable.
func (c *Cards) sharedOrigins(row readmodel.Row) error {
	direct, earlier, ok := originIDs(metadata(row))
	if !ok {
		return ErrHidden
	}
	wanted := map[string]bool{}
	for _, v := range slices.Concat(direct, earlier) {
		id, valid := validID(v)
		if !valid {
			return ErrHidden
		}
		wanted[id] = true
	}
	kept := maps.Clone(wanted)
	kept[as[string](row["id"])] = true
	if err := c.loadOrigins(maps.Clone(wanted), false); err != nil {
		return err
	}
	for id := range wanted {
		if err := c.sharedOrigin(id, kept); err != nil {
			return err
		}
	}
	return c.sharedDonors(row)
}

func (c *claims) localClaims(row readmodel.Row) error {
	cuts, valid := captureCuts(row)
	list, ok := field(row, "claims", []any{}).([]any)
	if !valid || !ok {
		return ErrHidden
	}
	var protected []window
	for _, v := range list {
		claim := as[map[string]any](v)
		id, valid := validID(claim["conversation_id"])
		if !valid {
			return ErrHidden
		}
		span, err := claimWindow(claim)
		if err != nil {
			return err
		}
		protected = append(protected, span)
		c.others[id] = append(c.others[id], claim)
	}
	c.removed = append(c.removed, cuts.applied...)
	c.removed = append(c.removed, subtract(cuts.waiting, protected)...)
	return nil
}

func restoreSpeakers(card, row readmodel.Row) {
	shown, original := as[[]any](card["transcript_segments"]), as[[]any](row["transcript_segments"])
	if len(shown) == len(original) {
		for i, line := range shown {
			maps.Copy(as[map[string]any](line), pick(as[map[string]any](original[i]), "person_id", "speaker_id"))
		}
	}
}

// A sync donor marker revokes the shared card regardless of its timestamps.
// Follow just the recordings of this card, even when Cards caches a whole page.
func (c *Cards) sharedDonors(row readmodel.Row) error {
	groups := []any{row["sync_merged_from"]}
	for _, id := range recordingIDs(as[string](row["id"]), as[[]any](row["v3_recording_ids"])) {
		for range maxMergeHops {
			src := c.sources[id].fields
			groups = append(groups, src["sync_merged_from"])
			next, ok := validID(src["sync_merged_into"])
			if !ok {
				break
			}
			id = next
		}
	}
	groups = slices.DeleteFunc(groups, func(v any) bool { return !truthy(v) })
	ids, ok := previewOriginIDs("", groups)
	if !ok {
		return ErrHidden
	}
	if len(ids) == 0 {
		return nil
	}
	marks, err := c.read.GetMany(markers, ids)
	if err != nil {
		return unread(err)
	}
	if len(marks) != len(ids) {
		return ErrUnread
	}
	for _, mark := range marks {
		if mark.Exists {
			return ErrHidden
		}
	}
	return nil
}

func (c *Cards) moved(id string, kept map[string]bool) (bool, error) {
	for range maxMergeHops {
		next, ok := validID(c.origins[id].fields["sync_merged_into"])
		if !ok {
			return false, nil
		}
		if kept[next] {
			return true, nil
		}
		if _, loaded := c.origins[next]; !loaded {
			if len(c.origins) >= mergeLimit {
				return false, nil
			}
			if err := c.loadOrigins(map[string]bool{next: true}, false); err != nil {
				return false, err
			}
		}
		id = next
	}
	return false, nil
}

func (c *Cards) sharedOrigin(id string, kept map[string]bool) error {
	src := c.origins[id]
	f := src.fields
	if src.marked && !kept[src.redirect] || truthy(f["is_locked"]) || playback.Withdrawn(f) {
		return ErrHidden
	}
	if truthy(f["deleted"]) {
		moved, err := c.moved(id, kept)
		if err != nil {
			return err
		}
		if !moved {
			return ErrHidden
		}
	}
	if ok, err := c.PairingAllows(f); err != nil {
		return err
	} else if !ok {
		return ErrHidden
	}

	return nil
}
