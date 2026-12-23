package main

import "github.com/BasedHardware/omi/backend-go/internal/platform/docstore"

// A merge redirects at most once per absorbed row. The cap only stops corrupt data.
const maxMergeHops = 16

// conversationDeleted reports whether a conversation and everything it was merged into are gone.
// A merge marks the absorbed row deleted and names the row that now holds its words. Those words
// go when that row is deleted, so the redirect alone is not a deletion. The deletion of the
// surviving row queues its own notice for every absorbed ID.
func conversationDeleted(tx *docstore.Tx, uid, id string) (bool, error) {
	for hop := range maxMergeHops {
		if hop > 0 {
			// Accepting a deletion writes this before the row is removed.
			tombstone, err := docstore.Doc("users", uid, "deleted_conversations", id)
			if err != nil {
				return false, err
			}
			if gone, err := tx.Get(tombstone, &struct{}{}); err != nil || gone {
				return gone, err
			}
		}
		ref, err := docstore.Doc("users", uid, "conversations", id)
		if err != nil {
			return false, err
		}
		var data struct {
			Deleted    bool   `firestore:"deleted"`
			MergedInto string `firestore:"sync_merged_into"`
		}
		exists, err := tx.Get(ref, &data)
		if err != nil {
			return false, err
		}
		if !exists || (data.Deleted && data.MergedInto == "") {
			return true, nil
		}
		if !data.Deleted {
			return false, nil
		}
		id = data.MergedInto
	}
	// A loop shows no deletion, so keep the words.
	return false, nil
}
