package disclosure

import (
	"maps"
	"path"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func syncedSpeech(row readmodel.Row) bool {
	lines, ok := row["transcript_segments"].([]any)
	if !ok {
		return row["has_sync_speech"] == true || truthy(row["sync_content_revision"]) || row["sync_live_target"] == false
	}
	var batch, other bool
	for _, raw := range lines {
		scope := as[string](as[map[string]any](raw)["speaker_id_scope"])
		if strings.HasPrefix(scope, "sync:") {
			return true
		}
		if strings.HasPrefix(scope, "final:batch:") && !strings.HasPrefix(scope, "final:batch:conversation:") {
			batch = true
		} else {
			other = true
		}
	}
	if !batch || row["record_lane_owner"] == "batch_live_v1" || row["record_lane_owner"] == "batch_sync_v1" || truthy(row["server_batch_only"]) || row["server_batch_audio_start"] != nil {
		return false
	}
	if truthy(row["sync_live_target"]) {
		return other
	}
	return row["sync_live_target"] == false || as[int64](row["sync_content_revision"]) > 0
}

// Distinct synchronized copies can be affected by a deletion on a recording
// outside the provenance tree. Never infer their clearance from the tree alone.
// Cache both cut probes in the same snapshot for every mixed card on a page.
func (c *Cards) probeCopies() error {
	if c.copyCuts != nil {
		return nil
	}
	read, ok := c.read.(interface {
		StreamChildren(docstore.Stream, func(docstore.ScanRow) (bool, error)) error
	})
	if !ok {
		return ErrUnread
	}
	found := map[string]readmodel.Row{}
	for _, key := range []string{"deleted_spans", "send_blocked_spans"} {
		q := docstore.Stream{Collection: conversations, Fields: []string{"deleted_spans", "send_blocked_spans", "owner_uid", "data_protection_level"}, Filters: []docstore.Filter{{Field: key, Operator: "!=", Value: []any{}}}, Limit: 65}
		n := 0
		err := read.StreamChildren(q, func(r docstore.ScanRow) (bool, error) {
			n++
			found[path.Base(r.Path)] = r.Fields
			return true, nil
		})
		if err != nil {
			return unread(err)
		}
		if n == q.Limit {
			return ErrUnread
		}
	}
	c.copyCuts = found
	return nil
}

func (c *Cards) copyEvidence(row readmodel.Row) error {
	if !syncedSpeech(row) {
		return nil
	}
	if err := c.probeCopies(); err != nil {
		return err
	}
	span, ok := bounds(row)
	if !ok {
		return ErrHidden
	}
	margin := 10 * time.Second
	if c.ownerPage {
		margin += 180 * time.Second
	}
	span.start, span.end = span.start.Add(-margin), span.end.Add(margin)
	wanted := map[string]bool{}
	for id, source := range c.copyCuts {
		if id == row["id"] || slices.Contains(as[[]any](row["v3_recording_ids"]), any(id)) {
			continue
		}
		if err := c.nearbyCuts(source, span, wanted); err != nil {
			return err
		}
	}
	return c.checkCopyMarkers(slices.Sorted(maps.Keys(wanted)))
}

func (c *Cards) nearbyCuts(source readmodel.Row, span window, wanted map[string]bool) error {
	for _, key := range []string{"deleted_spans", "send_blocked_spans"} {
		list, ok := field(source, key, []any{}).([]any)
		if !ok {
			return ErrUnread
		}
		for _, v := range list {
			w, id, ok := captureSpan(v)
			if !ok {
				return ErrUnread
			}
			if !w.overlaps(span) {
				continue
			}
			if field(source, "owner_uid", c.owner) != c.owner || source["data_protection_level"] == "private" {
				return ErrUnread
			}
			if _, valid := validID(id); valid {
				wanted[id] = true
			}
		}
	}
	return nil
}

func (c *Cards) checkCopyMarkers(ids []string) error {
	mask := []string{"delete_scope", "erases_voice_samples", "kept_by_merge", "sync_merged_into", "erased_with", "transcript_corrections_moved_to"}
	for batch := range slices.Chunk(ids, 100) {
		rows, err := c.read.GetMasked(markers, batch, mask)
		if err != nil {
			return unread(err)
		}
		if len(rows) != len(batch) {
			return ErrUnread
		}
		for _, r := range rows {
			mark := r.Fields
			if mark["delete_scope"] == "not_by_person" || mark["erases_voice_samples"] != true {
				continue
			}
			if !slices.ContainsFunc(mask[2:], func(key string) bool { return truthy(mark[key]) }) {
				// The tenant read does not carry the relative creation times needed
				// to resolve a potential user-erased sync copy. Withhold the result.
				return ErrUnread
			}
		}
	}
	return nil
}
