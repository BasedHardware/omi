package docstore

import "time"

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
	deleted, missing, err := t.conversationDeletion(uid, id, false)
	return deleted || missing, err
}

// VerifyConversationDeletion distinguishes absence from an accepted deletion for
// inferred cleanup. Publication must still refuse either outcome.
func (t *Tx) VerifyConversationDeletion(uid, id string) (deleted, missing bool, err error) {
	return t.conversationDeletion(uid, id, true)
}

type deletionLink struct {
	Deleted     bool   `firestore:"deleted"`
	MergedInto  string `firestore:"sync_merged_into"`
	KeptByMerge bool   `firestore:"kept_by_merge"`
}

func (t *Tx) conversationDeletion(uid, id string, verify bool) (deleted, missing bool, err error) {
	for hop := range maxMergeHops {
		link, exists, err := t.deletionLink(uid, id, verify, hop)
		if err != nil {
			return false, false, err
		}
		if !exists {
			return false, true, nil
		}
		if !link.Deleted || link.MergedInto == "" {
			return link.Deleted, false, nil
		}
		id = link.MergedInto
	}
	// A loop shows no deletion, so keep the words.
	return false, false, nil
}

func (t *Tx) deletionLink(uid, id string, verify bool, hop int) (deletionLink, bool, error) {
	var link deletionLink
	if verify || hop > 0 {
		ref, err := Doc("users", uid, ConversationTombstones, id)
		if err != nil {
			return link, false, err
		}
		if exists, err := t.Get(ref, &link); err != nil || exists {
			// A legacy merge donor marker can lack the survivor's ID.
			if verify && link.KeptByMerge && link.MergedInto == "" {
				return link, false, err
			}
			// A marker left by a merge redirects cleanup to the survivor.
			// Publication retains its existing refusal on any survivor marker.
			link.Deleted = true
			if !verify {
				link.MergedInto = ""
			}
			return link, exists, err
		}
	}
	ref, err := Doc("users", uid, "conversations", id)
	if err != nil {
		return link, false, err
	}
	exists, err := t.Get(ref, &link)
	return link, exists, err
}
