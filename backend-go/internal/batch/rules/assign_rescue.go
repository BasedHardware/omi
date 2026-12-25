package rules

import "time"

// ClaimedWhole is the card that claims every moment of a piece of a recording, or "".
func ClaimedWhole(recording AssignmentRow, start, end time.Time) string {
	for _, raw := range assignList(recording["claims"]) {
		if claim, ok := assignReadClaim(raw); ok && !claim.start.After(start) && !claim.end.Before(end) {
			return claim.card
		}
	}
	return ""
}

// TakesRescuedWords reports whether late words from start to end only extend the card's
// transcript. The builder keeps speech inside a finished card's span and claim with that
// card. A day after the card ended it writes no new notes for it, unless the owner ended
// it by hand, it had none yet, or the words could turn a hidden card into a listed one.
func TakesRescuedWords(card AssignmentRow, start, end, now time.Time) bool {
	from, to := assignTime(card, "started_at"), assignTime(card, "finished_at")
	return !assignAny(card, "deleted", "is_deleted", "discarded", "sync_merged_into", "v3_claims_transferred_to",
		"home_hidden", "v3_unlocked", "v3_process_pending", "manual_end", "v3_end_record", "v3_end_words_until") &&
		assignTruthy(card["v3_notes_written"]) && assignText(card, "kind") == "conversation" &&
		!from.IsZero() && !from.After(start) && !to.Before(end) && now.Sub(to) > 24*time.Hour
}
