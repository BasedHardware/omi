package chatstream

// ContentBlocks derives the chip ID from the final reply ID, including on save fallback.
func (r Reply) ContentBlocks() []map[string]string {
	if r.FollowUp == "" {
		return []map[string]string{}
	}
	return []map[string]string{{"type": "followUp", "id": r.ID + ":followup", "text": r.FollowUp}}
}
