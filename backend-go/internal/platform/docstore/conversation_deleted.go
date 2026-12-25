package docstore

import (
	"slices"
	"time"
)

// ConversationTombstone retains only the timing and merge evidence needed
// to rule out a deleted recording when an upload lost its original binding.
func ConversationTombstone(id string, row map[string]any, now time.Time) map[string]any {
	marker := map[string]any{"conversation_id": id, "deleted_at": now,
		"created_at": row["created_at"], "started_at": row["started_at"]}
	if len(row) > 0 {
		// The row goes first. A held source copy may still owe words to the conversation that took
		// it in, or to a card (held_copy_deletions.py). Nil says that nothing took it in, and
		// without a row nobody can say. A manual merge uses the second field.
		marker["merged_into"] = row["sync_merged_into"]
		if target, ok := row["sync_merged_into"].(string); !ok || target == "" {
			marker["merged_into"] = row["transcript_corrections_moved_to"]
		}
	}
	if claims, ok := row["claims"].([]any); ok && len(claims) > 0 {
		cards := []string{}
		for _, claim := range claims {
			card := "" // An unreadable claim names no card, and the copy stays.
			if fields, ok := claim.(map[string]any); ok {
				if id, ok := fields["conversation_id"].(string); ok {
					card = id
				}
			}
			cards = append(cards, card)
		}
		slices.Sort(cards)
		marker["claimed_by"] = slices.Compact(cards)
	}
	if sources, ok := row["sync_merged_from"].([]any); len(sources) > 0 || (!ok && row["sync_merged_from"] != nil) {
		marker["has_merged_sources"] = true
	}
	// A manual merge names its sources here. Its own times come from one
	// source and cannot exclude the others.
	if external, ok := row["external_data"].(map[string]any); ok && external["merge_metadata"] != nil {
		marker["has_merged_sources"] = true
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
	for hop := range maxMergeHops {
		if hop > 0 {
			// Accepting a deletion writes this before the row is removed.
			tombstone, err := Doc("users", uid, "deleted_conversations", id)
			if err != nil {
				return false, err
			}
			if gone, err := t.Get(tombstone, &struct{}{}); err != nil || gone {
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
