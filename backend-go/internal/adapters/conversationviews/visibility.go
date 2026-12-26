package conversationviews

import "time"

// A user action overrides both legacy rule discards and temporary sync holds.
func (row storedDetail) curated() bool {
	return row.UserKept || row.HasPhotos || len(row.InlinePhotos) > 0 || row.UserTitle != "" || row.Starred || row.FolderUserSet
}

func (row storedDetail) pending(now time.Time) bool {
	if row.curated() {
		return false
	}
	var expires float64
	switch v := row.BridgePending["expires_at"].(type) {
	case float64:
		expires = v
	case int64:
		expires = float64(v)
	default:
		return false
	}
	return now.IsZero() || expires > float64(now.Unix())+float64(now.Nanosecond())/1e9
}

func (row storedDetail) ruleDiscard() bool {
	d := row.RelevanceDecision
	if row.Status == nil || *row.Status != "completed" || row.curated() || d["verdict"] != "discard" || d["decided_by"] != "rule" {
		return false
	}
	switch d["reason"] {
	case "no_content_words", "filler_only", "mic_check", "empty_transcript":
		return true
	}
	return false
}

// Only owner views have evaluated these receipts. Shared and committed
// projections continue to refuse rows requiring a visibility decision.
func applyVisibility(row *storedDetail, now time.Time, explicitArchive bool) error {
	if row.Locked {
		return nil
	}
	discard := row.ruleDiscard()
	if !explicitArchive && (discard || row.pending(now)) {
		return ErrMissing
	}
	row.Discarded = row.Discarded || discard
	row.BridgePending, row.RelevanceDecision = nil, nil
	return nil
}

func visibilityFields(fields map[string]any) storedDetail {
	var row storedDetail
	if photos, ok := fields["photos"].([]any); ok {
		row.InlinePhotos = photos
	}
	if pending, ok := fields["sync_bridge_pending"].(map[string]any); ok {
		row.BridgePending = pending
	}
	if decision, ok := fields["relevance_decision"].(map[string]any); ok {
		row.RelevanceDecision = decision
	}
	if title, ok := fields["user_title"].(string); ok {
		row.UserTitle = title
	}
	if status, ok := fields["status"].(string); ok {
		row.Status = &status
	}
	row.HasPhotos = boolField(fields, "has_photos")
	row.Starred = boolField(fields, "starred")
	row.UserKept = boolField(fields, "sync_relevance_user_kept")
	row.FolderUserSet = boolField(fields, "folder_user_set")
	return row
}
