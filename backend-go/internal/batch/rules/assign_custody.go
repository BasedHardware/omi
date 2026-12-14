package rules

import (
	"maps"
	"slices"
	"strings"
	"time"
)

type assignmentClaim struct {
	card       string
	start, end time.Time
}

type assignmentClaimWork struct {
	key assignmentClaim
	row AssignmentRow
}

type assignmentSpeech struct {
	start, end time.Time
	id, text   string
}

type assignCustodyBook struct {
	sources map[string]AssignmentRow
	speech  map[string][]assignmentSpeech
	cards   map[string]AssignmentRow
	patches map[string]AssignmentRow
	merged  []assignmentClaimWork
}

// assignment.py:1136-1179 and sync_custody.py:43-151 move only transcript-only
// claims whose exact speech and source IDs are still held by their card.
func (s *assignSnapshot) assignCustody(result AssignmentRow, m assignMatch, records []string) (map[string]AssignmentRow, []string) {
	canonical := assignText(result, "id")
	donors := map[string]AssignmentRow{}
	var ids []string
	for _, id := range records {
		row := m.rows[id]
		if id != canonical && assignAny(row, "claims", "deleted_spans") {
			donors[id] = row
			ids = append(ids, id)
		}
	}
	if len(ids) == 0 {
		return nil, nil
	}
	book := assignCustodyBook{sources: donors, speech: map[string][]assignmentSpeech{}, cards: map[string]AssignmentRow{},
		patches: map[string]AssignmentRow{}}
	if !book.readSources(result, ids) {
		return nil, ids
	}
	for _, id := range ids {
		for _, raw := range assignList(donors[id]["claims"]) {
			claim, ok := assignReadClaim(raw)
			if !ok || !s.attachClaim(&book, claim, raw, id, canonical) {
				return nil, ids
			}
		}
		book.patches[id] = AssignmentRow{"claims": []AssignmentRow{}}
	}
	claims := make([]AssignmentRow, 0, len(book.merged))
	for _, claim := range book.merged {
		claims = append(claims, claim.row)
	}
	result["claims"], result["v3_pending"] = claims, true
	result["v3_pending_since"] = assignFirstTime(assignTime(result, "v3_pending_since"), s.Now)
	return book.patches, nil
}

func (b *assignCustodyBook) readSources(result AssignmentRow, ids []string) bool {
	if len(ids) > 8 || !assignTruthy(result["recording"]) || assignAny(result, "deleted", "discarded", "sync_merged_into", "_v3_unreadable") ||
		assignText(result, "data_protection_level") == "private" {
		return false
	}
	canonical := assignText(result, "id")
	sources := maps.Clone(b.sources)
	sources[canonical] = result
	claimCount := 0
	for id, row := range sources {
		if !assignTruthy(row["recording"]) || assignAny(row, "is_locked", "audio_files", "deleted_spans", "v3_audio_erased", "v3_audio_purge_pending", "v3_backfill_run") {
			return false
		}
		lines, ok := assignReadSpeech(row)
		if !ok {
			return false
		}
		b.speech[id] = lines
		claimCount += len(assignList(row["claims"]))
	}
	if claimCount > 64 {
		return false
	}
	for _, row := range assignList(result["claims"]) {
		key, ok := assignReadClaim(row)
		if !ok {
			return false
		}
		b.upsertClaim(assignmentClaimWork{key: key, row: row}, true)
	}
	return true
}

func assignReadClaim(raw AssignmentRow) (assignmentClaim, bool) {
	key := assignmentClaim{assignText(raw, "conversation_id"), assignTime(raw, "start"), assignTime(raw, "end")}
	return key, key.card != "" && !strings.Contains(key.card, "/") && !key.start.IsZero() && !key.end.IsZero() && !key.end.Before(key.start)
}

func assignReadSpeech(row AssignmentRow) ([]assignmentSpeech, bool) {
	origin := assignTime(row, "started_at")
	segments := assignList(row["transcript_segments"])
	if origin.IsZero() || len(segments) > 4096 {
		return nil, false
	}
	result := make([]assignmentSpeech, 0, len(segments))
	for _, segment := range segments {
		text := strings.TrimSpace(assignText(segment, "text"))
		start, end := assignNumber(segment, "start"), assignNumber(segment, "end")
		if text != "" {
			if !assignNumeric(segment, "start") || !assignNumeric(segment, "end") || !assignFinite(start) || !assignFinite(end) {
				return nil, false
			}
			result = append(result, assignmentSpeech{assignAdd(origin, start), assignAdd(origin, end), assignText(segment, "id"), text})
		}
	}
	return result, true
}

func (b *assignCustodyBook) upsertClaim(in assignmentClaimWork, replace bool) {
	for i, previous := range b.merged {
		if previous.key == in.key {
			if replace {
				b.merged[i] = in
			}
			return
		}
	}
	b.merged = append(b.merged, in)
}

func (s *assignSnapshot) attachClaim(b *assignCustodyBook, claim assignmentClaim, raw AssignmentRow, donor, canonical string) bool {
	card := b.cards[claim.card]
	if card == nil {
		card = s.conversation(claim.card)
		if card == nil || s.tombstone(claim.card) || !assignTruthy(card["v3_derived"]) ||
			assignAny(card, "deleted", "is_locked", "sync_merged_into", "v3_claims_transferred_to", "v3_backfill_run") {
			return false
		}
		lines, ok := assignReadSpeech(card)
		if !ok {
			return false
		}
		b.cards[claim.card], b.speech[claim.card] = card, lines
	}
	sources := assignStrings(card["v3_recording_ids"])
	if !slices.Contains(sources, donor) || len(sources) > 16 || b.cardPlaysDonor(card) ||
		!b.claimProven(claim, donor, canonical, card) {
		return false
	}
	b.upsertClaim(assignmentClaimWork{key: claim, row: raw}, false)
	if prior := b.patches[claim.card]; prior != nil {
		sources = assignStrings(prior["v3_recording_ids"])
	}
	b.patches[claim.card] = AssignmentRow{"v3_recording_ids": assignV3Sources(sources, donor, canonical)}
	return true
}

func (b *assignCustodyBook) cardPlaysDonor(card AssignmentRow) bool {
	for _, key := range []string{"recording_pieces", "audio_files"} {
		for _, row := range assignList(card[key]) {
			if b.sources[assignText(row, "recording_id")] != nil {
				return true
			}
		}
	}
	return false
}

func (b *assignCustodyBook) claimProven(claim assignmentClaim, donor, canonical string, card AssignmentRow) bool {
	for _, work := range b.merged {
		key := work.key
		if key.card != claim.card && (assignClaimOverlap(key.start, key.end, claim.start, claim.end) ||
			assignClaimOverlap(claim.start, claim.end, key.start, key.end)) {
			return false
		}
	}
	covered, original := assignClaimSpeech(b.speech[canonical], claim), assignClaimSpeech(b.speech[donor], claim)
	if len(original) == 0 {
		return false
	}
	for line := range original {
		if !covered[line] {
			return false
		}
	}
	return assignCardCoversClaim(covered, b.speech[claim.card], claim, card)
}

func assignCardCoversClaim(covered map[assignmentSpeech]bool, cardSpeech []assignmentSpeech, claim assignmentClaim, card AssignmentRow) bool {
	seen := map[assignmentSpeech]bool{}
	for _, line := range cardSpeech {
		seen[line] = true
	}
	cardStart, cardEnd := assignTime(card, "started_at"), assignTime(card, "finished_at")
	if cardStart.IsZero() || cardEnd.IsZero() {
		return false
	}
	for line := range covered {
		if !seen[line] || line.id == "" || line.end.Before(line.start) ||
			line.start.Before(assignLater(claim.start, cardStart)) || line.end.After(minTime(claim.end, cardEnd)) {
			return false
		}
	}
	return true
}

func assignClaimSpeech(lines []assignmentSpeech, claim assignmentClaim) map[assignmentSpeech]bool {
	held := map[assignmentSpeech]bool{}
	for _, line := range lines {
		if assignClaimOverlap(line.start, line.end, claim.start, claim.end) {
			held[line] = true
		}
	}
	return held
}

func assignClaimOverlap(left, right, start, end time.Time) bool {
	return left.Before(end) && right.After(start) || left.Equal(right) && !left.Before(start) && !left.After(end)
}

func assignV3Sources(sources []string, donor, canonical string) []string {
	seen := map[string]bool{}
	result := make([]string, 0, len(sources))
	for _, id := range sources {
		if id == donor {
			id = canonical
		}
		if !seen[id] {
			result = append(result, id)
			seen[id] = true
		}
	}
	return result
}

func (s *assignSnapshot) replanCustody(m assignMatch, donors []string) (AssignmentPlan, error) {
	own := m.target.anchorID
	if slices.Contains(donors, own) {
		if m.target.id != "" || own == s.custodyAnchor {
			return AssignmentPlan{}, AssignmentError("v3_custody")
		}
		s.custodyAnchor = own
	}
	for _, id := range donors {
		if id != s.custodyAnchor {
			s.excluded[id] = true
		}
	}
	return s.planMerge(m.target)
}

func (s *assignSnapshot) custodyDonorIDs(m assignMatch) []string {
	canonical := assignCanonical(m, assignText(s.Incoming, "id"), s.Policy.MergeBeforeProcessing)
	var donors []string
	for id, row := range m.rows {
		if id != canonical && assignAny(row, "claims", "deleted_spans") {
			donors = append(donors, id)
		}
	}
	return donors
}
