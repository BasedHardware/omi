package disclosure

import (
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// WithdrawnSources reports, for each card of a list page, whether a recording or a merged
// conversation behind it was withdrawn. Such a card must be projected before it is served. Each
// source is read once for the page, in the page's snapshot.
func (c *Cards) WithdrawnSources(rows []readmodel.Row) ([]bool, error) {
	recordings, origins := make([][]string, len(rows)), make([][]string, len(rows))
	sources, merged := map[string]bool{}, map[string]bool{}
	for i, row := range rows {
		if truthy(row["is_locked"]) {
			continue // A locked card carries no speech and no note.
		}
		recordings[i] = recordingIDs(as[string](row["id"]), as[[]any](row["v3_recording_ids"]))
		for _, id := range recordings[i] {
			sources[id] = true
		}
		origins[i] = ordinaryOrigins(row)
		for _, id := range origins[i] {
			merged[id] = true
		}
	}
	for batch := range slices.Chunk(slices.Sorted(maps.Keys(sources)), 100) {
		if err := c.load(batch); err != nil {
			return nil, err
		}
	}
	if err := c.loadOrigins(merged, false); err != nil {
		return nil, err
	}
	out := make([]bool, len(rows))
	for i := range rows {
		out[i] = slices.ContainsFunc(origins[i], func(id string) bool { return playback.Withdrawn(c.origins[id].fields) })
		gone, err := c.anyWithdrawn(recordings[i])
		if err != nil {
			return nil, err
		}
		out[i] = out[i] || gone
	}
	return out, nil
}

// ordinaryOrigins names the conversations a mixed merge took speech from.
func ordinaryOrigins(row readmodel.Row) []string {
	if !Mixed(row) {
		return nil
	}
	var ids []string
	for _, part := range leaves(row) {
		if part.ordinary {
			ids = append(ids, part.chain...)
		}
	}
	return ids
}

func (c *Cards) anyWithdrawn(ids []string) (bool, error) {
	for _, id := range ids {
		if gone, err := c.withdrawn(id); err != nil || gone {
			return gone, err
		}
	}
	return false, nil
}

// withdrawn follows a recording's merges, as resolve does.
func (c *Cards) withdrawn(id string) (bool, error) {
	for range maxMergeHops {
		if err := c.load([]string{id}); err != nil {
			return false, err
		}
		fields := c.sources[id].fields
		if playback.Withdrawn(fields) {
			return true, nil
		}
		next, ok := validID(fields["sync_merged_into"])
		if !ok {
			return false, nil
		}
		id = next
	}
	return false, nil
}
