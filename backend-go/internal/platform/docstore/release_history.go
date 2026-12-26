package docstore

import (
	"path"
	"time"
)

// ReleaseHistory contains only time bounds. An unknown bound cannot exclude
// a file, and a partial history cannot prove a release is safe.
type ReleaseHistory struct {
	deletions  []releaseWindow
	incomplete bool
}

type releaseWindow struct{ start, end time.Time }

// MayInclude reports whether a deleted recording could include this upload.
func (h ReleaseHistory) MayInclude(start, end time.Time, untrusted bool) bool {
	if h.incomplete {
		return true
	}
	for _, d := range h.deletions {
		if untrusted || ((d.end.IsZero() || !d.end.Before(start)) && (d.start.IsZero() || !d.start.After(end))) {
			return true
		}
	}
	return false
}

func releaseDate(raw any) time.Time {
	if at, ok := raw.(time.Time); ok {
		return at
	}
	return time.Time{}
}

func deletionWindow(fields map[string]any) releaseWindow {
	until := releaseDate(fields["deleted_at"])
	if fields["has_merged_sources"] == true || fields["sync_merged_from"] != nil || fields["smart_merge"] != nil {
		return releaseWindow{end: until}
	}
	start := releaseDate(fields["started_at"])
	created := releaseDate(fields["created_at"])
	if created.Before(start) {
		start = created
	}
	if finish, ok := fields["finished_at"].(time.Time); ok && !start.IsZero() && finish.After(start) {
		until = finish
	}
	return releaseWindow{start, until}
}

// ReleaseHistory reads owner tombstones and outstanding notices in the same
// snapshot as the protected write. A merge can leave just a deleted donor.
// Query by name to include markers with no time and bound orphaned histories.
func (t *Tx) ReleaseHistory() (ReleaseHistory, error) {
	const limit = 2000
	var h ReleaseHistory
	user, err := Doc("users", t.owner)
	if err != nil {
		return h, err
	}
	seen := map[string]bool{}
	budget := limit
	read := func(row ScanRow) (bool, error) {
		if budget == 0 {
			h.incomplete = true
			return true, nil
		}
		budget--
		id := path.Base(row.Path)
		if !seen[id] {
			seen[id] = true
			h.deletions = append(h.deletions, deletionWindow(row.Fields))
		}
		return false, nil
	}
	for _, collection := range []string{"deleted_conversations", "conversations"} {
		query := t.store.client.Doc(user.path).Collection(collection).Query
		if collection == "conversations" {
			query = query.Where("deleted", "==", true)
		}
		query = query.Select("started_at", "created_at", "finished_at", "deleted_at", "has_merged_sources", "sync_merged_from", "smart_merge").Limit(budget + 1)
		if err = t.each(query, read); err != nil || h.incomplete {
			return h, err
		}
	}
	jobs := t.store.client.Collection("conversation_batch_purge_jobs").Where("go_owner", "==", t.owner).Select("conversation_id").Limit(budget + 1)
	err = t.each(jobs, func(row ScanRow) (bool, error) {
		id, ok := row.Fields["conversation_id"].(string)
		h.incomplete = !ok || budget == 0 || !seen[id]
		budget--
		return h.incomplete, nil
	})
	return h, err
}
