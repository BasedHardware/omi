package docstore

import (
	"strings"
	"time"
)

// maxDocumentID is Firestore's limit in bytes.
const maxDocumentID = 1500

// ConversationMarkerIDs lists the ids a deletion marker of this conversation can have: its document
// id, and a stored id that differs. A stored id no document can have names no marker, and asking
// for it would fail the read.
func ConversationMarkerIDs(id string, row map[string]any) []string {
	stored, ok := row["id"].(string)
	reserved := len(stored) >= 4 && strings.HasPrefix(stored, "__") && strings.HasSuffix(stored, "__")
	if !ok || stored == id || reserved || len(stored) > maxDocumentID || !validSegment(stored) {
		return []string{id}
	}
	return []string{id, stored}
}

// ConversationTombstones is the tenant collection of conversation deletion records.
const ConversationTombstones = "deleted_conversations"

// ConversationDeletionFlag checks the two stored spellings on the selected row.
// Unlike Tx.ConversationDeleted it never follows a merge to another conversation.
func ConversationDeletionFlag(row map[string]any) bool {
	return row["deleted"] == true || row["is_deleted"] == true
}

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
	for hop := range maxMergeHops {
		if hop > 0 {
			// Accepting a deletion writes this before the row is removed.
			tombstone, err := Doc("users", uid, ConversationTombstones, id)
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
