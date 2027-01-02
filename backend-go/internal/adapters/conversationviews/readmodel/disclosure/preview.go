package disclosure

import (
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// PreviewAllowed checks an owner's note when multipart verification failed. There are
// no lines to trim, so only proof for the entire card can authorize the note.
func (c *Cards) PreviewAllowed(row readmodel.Row) bool {
	cid, ok := validID(row["id"])
	if playback.Withdrawn(row) || StandaloneRanges(row) || !ok || field(row, "owner_uid", c.owner) != any(c.owner) || truthy(row["sync_merged_into"]) {
		return false
	}
	card, err := interval(row["started_at"], row["finished_at"])
	if err != nil {
		return false
	}
	if raw := row["v3_recording_ids"]; raw != nil {
		list, ok := raw.([]any)
		if !ok || len(list) > 0 && !c.previewSpan(cid, card, list, row) {
			return false
		}
	}
	return c.previewOrigins(cid, row)
}

func (c *Cards) previewSpan(cid string, card window, list []any, row readmodel.Row) bool {
	ids := recordingIDs(cid, list)
	if len(ids) == 0 {
		return false
	}
	var claims *claims
	var err error
	if Mixed(row) {
		if c.copyEvidence(row) != nil {
			return false
		}
		claims, err = c.mixedClaims(row, true)
	} else {
		claims, err = c.gather(cid, ids, true, nil)
	}
	return err == nil && !claims.uncertain && !claims.withheld && (!Mixed(row) || len(claims.others) == 0) && len(claims.elsewhere) == 0 &&
		!slices.ContainsFunc(claims.removed, card.overlaps) && claims.covers(card, claims.owned(card))
}

// Merges retain the original ids even after their rows disappear. Without lines,
// a missing origin cannot vouch for the note. Check both manual and sync origins.
func (c *Cards) previewOrigins(cid string, row readmodel.Row) bool {
	groups := []any{field(row, "sync_merged_from", []any{})}
	for _, src := range c.sources {
		groups = append(groups, field(src.fields, "sync_merged_from", []any{}))
	}
	external, ok := row["external_data"].(map[string]any)
	if !ok && row["external_data"] != nil {
		return false
	}
	if raw, exists := external["merge_metadata"]; exists {
		merge := as[map[string]any](raw)
		originals, _, valid := originIDs(merge)
		if !valid {
			return false
		}
		groups = append(groups, originals, field(merge, "earlier_source_ids", []any{}), field(merge, "joined_source_ids", []any{}))
	}
	ids, ok := previewOriginIDs(cid, groups)
	if !ok || c.load(ids) != nil {
		return false
	}
	for _, id := range ids {
		src, blocked, err := c.recording(id)
		if err != nil || blocked || src == nil || truthy(src["deleted"]) || truthy(src["deleted_spans"]) || truthy(src["send_blocked_spans"]) ||
			truthy(src["sync_merged_into"]) || truthy(src["v3_claims_transferred_to"]) {
			return false
		}
	}
	return true
}

func previewOriginIDs(cid string, groups []any) ([]string, bool) {
	ids := map[string]bool{}
	for _, group := range groups {
		values, ok := group.([]any)
		if !ok {
			return nil, false
		}
		for _, value := range values {
			id, valid := validID(value)
			if !valid || id == cid {
				return nil, false
			}
			ids[id] = true
		}
	}
	return slices.Sorted(maps.Keys(ids)), len(ids) <= 500
}
