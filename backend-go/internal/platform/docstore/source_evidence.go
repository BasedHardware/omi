package docstore

import (
	"maps"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// This file mirrors read_card (backend/utils/conversations/media_disclosure.py) as
// withheld_sources calls it, with require_sources: a card may be quoted only when every recording
// behind it is still there, names the card, and lost no time inside it.
//
// It compares times with the bounds of the card. Python also compares them with each line, because
// a line can run past the end of its card. The transcript is not read here.

// sourceSpan is a stretch of time on the recording clock.
type sourceSpan struct{ start, end time.Time }

func (s sourceSpan) overlaps(o sourceSpan) bool { return s.start.Before(o.end) && s.end.After(o.start) }

// prepareEvidence reads in batches what whole needs for the cards read so far: their recordings,
// the conversations their own claims name, and the markers of the cards that share a recording.
func (r *sourceReader) prepareEvidence() error {
	cards := maps.Clone(r.rows)
	var recordings, claimed []string
	for id, card := range cards {
		if ids, ok := recordingIDs(id, card.Fields); ok {
			recordings = append(recordings, ids...)
		}
		claimed = append(claimed, claimants(card.Fields)...)
	}
	if err := r.loadMerged(append(recordings, claimed...)); err != nil {
		return err
	}
	var neighbours []string
	for _, id := range recordings {
		row, ok, err := r.recording(id)
		if err != nil {
			return err
		}
		if ok {
			neighbours = append(neighbours, claimants(row)...)
		}
	}
	return r.mark(neighbours)
}

// recordingIDs returns the recordings a card was made from, or false when the list is malformed.
func recordingIDs(card string, row map[string]any) ([]string, bool) {
	raw, ok := row["v3_recording_ids"].([]any)
	if !ok {
		return nil, row["v3_recording_ids"] == nil
	}
	ids := make([]string, 0, len(raw))
	for _, item := range raw {
		id, text := item.(string)
		if !text || !StorableID(id) || id == card {
			return nil, false
		}
		if !slices.Contains(ids, id) {
			ids = append(ids, id)
		}
	}
	return ids, true
}

// sourceClaim is one conversation's claim on the time of a recording.
type sourceClaim struct {
	conversation string
	fields       map[string]any
}

// claimsOf returns the claims stored on a row, or false when one names no conversation.
func claimsOf(row map[string]any) ([]sourceClaim, bool) {
	stored, set := row["claims"]
	raw, ok := stored.([]any)
	if !ok {
		return nil, !set
	}
	claims := make([]sourceClaim, 0, len(raw))
	for _, item := range raw {
		fields, _ := item.(map[string]any)
		id, text := fields["conversation_id"].(string)
		if !text || !StorableID(id) {
			return nil, false
		}
		claims = append(claims, sourceClaim{id, fields})
	}
	return claims, true
}

func claimants(row map[string]any) []string {
	claims, _ := claimsOf(row)
	ids := make([]string, 0, len(claims))
	for _, claim := range claims {
		ids = append(ids, claim.conversation)
	}
	return ids
}

// whole reports whether nothing that this card was made from is gone or withheld.
func (r *sourceReader) whole(id string, row map[string]any) (bool, error) {
	ids, ok := recordingIDs(id, row)
	claims, valid := claimsOf(row)
	if !ok || !valid {
		return false, nil
	}
	var removed []sourceSpan
	for _, claim := range claims {
		if !r.claimLives(claim.conversation) {
			return false, nil
		}
	}
	for _, recording := range ids {
		source, usable, err := r.recording(recording)
		if err != nil || !usable {
			return false, err
		}
		gone, known := r.removedTime(id, source)
		if !known {
			return false, nil
		}
		removed = append(removed, gone...)
	}
	if len(removed) == 0 {
		return true, nil
	}
	start, okStart := sourceTime(row["started_at"])
	end, okEnd := sourceTime(row["finished_at"])
	card := sourceSpan{start, end}
	return okStart && okEnd && !slices.ContainsFunc(removed, card.overlaps), nil
}

// claimLives reports whether a conversation named by the card's own claims was not deleted or
// withdrawn. Python checks only its marker. A merge moves it, and then its marker or its target
// answers. One that left no trace withholds nothing.
func (r *sourceReader) claimLives(id string) bool {
	for range maxMergeHops + 1 {
		if _, marked := r.marked[id]; marked || !r.checked[id] {
			return false
		}
		row := r.rows[id]
		if !row.Exists {
			return true
		}
		if !r.owned(row.Fields) || r.rule.Hidden(row.Fields) {
			return false
		}
		into, merged := row.Fields["sync_merged_into"].(string)
		if !merged || into == "" {
			return !pyvalue.Truthy(row.Fields["deleted"])
		}
		if !StorableID(into) {
			return false
		}
		id = into
	}
	return false
}

// recording mirrors _resolve_source: the live recording that id stands for. It follows only merges
// whose survivor names every recording merged into it. False means that the recording is missing,
// deleted, withdrawn, locked or cannot be verified.
func (r *sourceReader) recording(id string) (map[string]any, bool, error) {
	var seen []string
	for range maxMergeHops {
		row := r.rows[id]
		if !row.Exists || slices.Contains(seen, id) {
			return nil, false, nil // A deletion marker leaves no row here either.
		}
		f := row.Fields
		if stored, set := f["id"]; set && stored != id || !r.owned(f) || r.rule.Hidden(f) || pyvalue.Truthy(f["is_locked"]) {
			return nil, false, nil
		}
		if allowed, err := r.pairingAllows(f); err != nil || !allowed {
			return nil, false, err
		}
		if target := f["sync_merged_into"]; pyvalue.Truthy(target) {
			into, ok := target.(string)
			claims, moved := f["v3_claims_transferred_to"]
			if !ok || !StorableID(into) || !pyvalue.Truthy(f["deleted"]) || cutRow(f) || moved && claims != into {
				return nil, false, nil
			}
			seen = append(seen, id)
			id = into
			continue
		}
		usable := !pyvalue.Truthy(f["deleted"]) && !pyvalue.Truthy(f["v3_claims_transferred_to"]) && survives(f, seen)
		return f, usable, nil
	}
	return nil, false, nil
}

// survives reports whether the lineage of a merge survivor names every recording merged into it.
func survives(row map[string]any, merged []string) bool {
	if len(merged) == 0 {
		return true
	}
	lineage, ok := row["sync_merged_from"].([]any)
	if !ok || slices.ContainsFunc(lineage, func(item any) bool {
		id, text := item.(string)
		return !text || !StorableID(id)
	}) {
		return false
	}
	return !slices.ContainsFunc(merged, func(id string) bool { return !slices.Contains(lineage, any(id)) })
}

// removedTime returns the time of a recording that may not be quoted: what its owner deleted, and
// what deleted conversations claimed of it. Time that waits for its deletion stays with the card
// that claims it. False means that the recording does not name the card or has unreadable times.
func (r *sourceReader) removedTime(card string, recording map[string]any) ([]sourceSpan, bool) {
	claims, valid := claimsOf(recording)
	removed, readable := cutSpans(recording, "deleted_spans")
	waiting, ok := cutSpans(recording, "send_blocked_spans")
	if !valid || !readable || !ok {
		return nil, false
	}
	claimed := false
	for _, claim := range claims {
		_, marked := r.marked[claim.conversation]
		own := claim.conversation == card
		if !own && !marked && (!pyvalue.Truthy(claim.fields["start"]) || !pyvalue.Truthy(claim.fields["end"])) {
			continue // A live neighbour without bounds removes nothing.
		}
		span, parsed := readSpan(claim.fields)
		if !parsed || marked && !span.start.Before(span.end) {
			return nil, false
		}
		switch {
		case own:
			claimed = true
			waiting = withoutSpan(waiting, span)
		case marked:
			removed = append(removed, span)
		}
	}
	return append(removed, waiting...), claimed
}

// cutSpans mirrors cut_windows: a cut at a single instant covers one microsecond.
func cutSpans(row map[string]any, field string) ([]sourceSpan, bool) {
	stored, set := row[field]
	raw, ok := stored.([]any)
	if !ok {
		return nil, !set
	}
	spans := make([]sourceSpan, 0, len(raw))
	for _, item := range raw {
		fields, _ := item.(map[string]any)
		span, valid := readSpan(fields)
		if !valid {
			return nil, false
		}
		if span.start.Equal(span.end) {
			span.end = span.start.Add(time.Microsecond)
		}
		spans = append(spans, span)
	}
	return spans, true
}

func readSpan(fields map[string]any) (sourceSpan, bool) {
	start, okStart := sourceTime(fields["start"])
	end, okEnd := sourceTime(fields["end"])
	return sourceSpan{start, end}, okStart && okEnd && !end.Before(start)
}

// withoutSpan takes the time of one claim out of spans.
func withoutSpan(spans []sourceSpan, claim sourceSpan) []sourceSpan {
	if !claim.start.Before(claim.end) {
		return spans
	}
	var left []sourceSpan
	for _, span := range spans {
		if !span.overlaps(claim) {
			left = append(left, span)
			continue
		}
		if span.start.Before(claim.start) {
			left = append(left, sourceSpan{span.start, claim.start})
		}
		if claim.end.Before(span.end) {
			left = append(left, sourceSpan{claim.end, span.end})
		}
	}
	return left
}
