package docstore

import "time"

// ConversationTombstone retains only the timing and merge evidence needed
// to rule out a deleted recording when an upload lost its original binding.
func ConversationTombstone(id string, row map[string]any, now time.Time) map[string]any {
	marker := map[string]any{"conversation_id": id, "deleted_at": now,
		"created_at": row["created_at"], "started_at": row["started_at"]}
	if sources, ok := row["sync_merged_from"].([]any); len(sources) > 0 || (!ok && row["sync_merged_from"] != nil) {
		marker["has_merged_sources"] = true
	}
	// A manual merge names its sources here. Its own times come from one
	// source and cannot exclude the others.
	if external, ok := row["external_data"].(map[string]any); ok && external["merge_metadata"] != nil {
		marker["has_merged_sources"] = true
	}
	// Proves to the rollback of that merge that its own card was deleted, and not another recording with the ID.
	if job, ok := row["merge_target_job_id"].(string); ok && job != "" {
		marker["merge_target_job_id"] = job
	}
	return marker
}

// A merge redirects at most once per absorbed row. The cap only stops corrupt data.
const maxMergeHops = 16

// ConversationDeleted reports whether a conversation and everything it was merged into are gone.
// A merge marks the absorbed row deleted and names the row that now holds its words. Those words
// go when that row is deleted, so the redirect alone is not a deletion. The deletion of the
// surviving row queues its own notice for every absorbed ID.
func (t *Tx) ConversationDeleted(uid, id string) (bool, error) {
	kept, err := t.mergedInto(uid, id)
	return err == nil && kept == "", err
}

// SurvivingConversation names the conversation that holds this one's words now, or "" once its owner
// has asked to delete it.
func (t *Tx) SurvivingConversation(uid, id string) (string, error) {
	if gone, err := t.deletionAccepted(uid, id); err != nil || gone {
		return "", err
	}
	return t.mergedInto(uid, id)
}

// deletionAccepted reads the marker that accepting a deletion writes before the row is removed.
func (t *Tx) deletionAccepted(uid, id string) (bool, error) {
	tombstone, err := Doc("users", uid, "deleted_conversations", id)
	if err != nil {
		return false, err
	}
	return t.Get(tombstone, &struct{}{})
}

// mergedInto follows the merges of a conversation to the row at their end, or "" if that is gone.
func (t *Tx) mergedInto(uid, id string) (string, error) {
	for hop := range maxMergeHops {
		if hop > 0 {
			if gone, err := t.deletionAccepted(uid, id); err != nil || gone {
				return "", err
			}
		}
		ref, err := Doc("users", uid, "conversations", id)
		if err != nil {
			return "", err
		}
		var data struct {
			Deleted    bool   `firestore:"deleted"`
			MergedInto string `firestore:"sync_merged_into"`
		}
		exists, err := t.Get(ref, &data)
		if err != nil || !exists || (data.Deleted && data.MergedInto == "") {
			return "", err
		}
		if !data.Deleted {
			return id, nil
		}
		id = data.MergedInto
	}
	// A loop shows no deletion, so keep the words.
	return id, nil
}
