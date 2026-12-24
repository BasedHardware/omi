package docstore

// A merge redirects at most once per absorbed row. The cap only stops corrupt data.
const maxMergeHops = 16

// ConversationDeleted reports whether a conversation and everything it was merged into are gone.
// A merge marks the absorbed row deleted and names the row that now holds its words. Those words
// go when that row is deleted, so the redirect alone is not a deletion. The deletion of the
// surviving row queues its own notice for every absorbed ID.
func (t *Tx) ConversationDeleted(uid, id string) (bool, error) {
	return t.followDeletion(uid, id, false)
}

// CaptureDeleted also checks the original marker. An unbound session
// may have no card yet. A broken redirect is ambiguous and must wait.
func (t *Tx) CaptureDeleted(uid, id string) (bool, error) {
	return t.followDeletion(uid, id, true)
}

func (t *Tx) followDeletion(uid, id string, capture bool) (bool, error) {
	limit := maxMergeHops
	if capture {
		limit++
	} // 16 donors plus the final live row.
	for hop := range limit {
		if capture || hop > 0 {
			if gone, err := t.deletionMarker(uid, id); err != nil || gone {
				return gone, err
			}
		}
		ref, err := Doc("users", uid, "conversations", id)
		if err != nil {
			return false, err
		}
		var data struct {
			Deleted    bool   `firestore:"deleted"`
			MergedInto string `firestore:"sync_merged_into"`
		}
		exists, err := t.Get(ref, &data)
		if err != nil {
			return false, err
		}
		if !exists {
			return !capture || hop != 0, nil
		}
		if data.MergedInto == "" || (!capture && !data.Deleted) {
			return data.Deleted, nil
		}
		id = data.MergedInto
	}
	// A loop cannot authorize erasure or publication.
	return capture, nil
}

// Accepting a deletion writes this before the row is removed.
func (t *Tx) deletionMarker(uid, id string) (bool, error) {
	ref, err := Doc("users", uid, "deleted_conversations", id)
	if err != nil {
		return false, err
	}
	return t.Get(ref, &struct{}{})
}
