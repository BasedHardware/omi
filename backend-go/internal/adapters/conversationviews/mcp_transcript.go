package conversationviews

import (
	"encoding/json"
	"fmt"
	"math"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (s *Store) mcpSegments(uid string, row storedDetail) ([]mcpDoc, error) {
	var data any
	var err error
	switch v := row.Transcript.(type) {
	case nil:
		return nil, nil
	case openedEnhancedParts:
		data = []any(v)
	default:
		if row.Protection == "enhanced" {
			if _, ok := v.(string); !ok {
				return nil, crypt.ErrUnreadable
			}
		}
		data, err = storedcodec.RevealJSON(s.codec, uid, v, row.Compressed)
	}
	if err != nil {
		return nil, err
	}
	parts, ok := data.([]any)
	if !ok {
		return nil, crypt.ErrUnreadable
	}
	out := make([]mcpDoc, 0, len(parts))
	for _, raw := range parts {
		seg, ok := raw.(mcpDoc)
		if !ok {
			return nil, crypt.ErrUnreadable
		}
		out = append(out, seg)
	}
	return out, nil
}

func cursorContext(uid string, q mcpoauth.ReadQuery) []byte {
	view := mcpDoc{"conversation_id": q.ID, "max_segments": q.MaxSegments, "max_chars": q.MaxChars, "fields": q.FieldSelection, "summary_only": q.Summary, "include_participants": q.Participants}
	if q.Format != "segments" {
		view["format"] = q.Format
	}
	raw, err := mcpoauth.CursorJSON(mcpDoc{"owner": uid, "view": view})
	if err != nil {
		return nil
	}
	return raw
}

type transcriptPosition struct {
	V          int    `json:"v"`
	Revision   string `json:"revision,omitempty"`
	Correction string `json:"correction,omitempty"`
	Offset     int    `json:"offset"`
	Char       int    `json:"char_offset"`
}

func (s *Store) mcpTranscript(uid string, row storedDetail, card mcpDoc, q mcpoauth.ReadQuery) (mcpDoc, error) {
	segments, err := s.mcpSegments(uid, row)
	if err != nil {
		return nil, err
	}
	pos := transcriptPosition{V: 1, Offset: q.Offset, Correction: row.mcpCorrection}
	if row.mcpRevision != "" {
		pos.V = 2
		pos.Revision = row.mcpRevision
	}
	aad := cursorContext(uid, q)
	if q.Cursor != "" {
		raw, e := s.codec.MCPCursor(q.Cursor, nil, aad)
		var decoded transcriptPosition
		if e != nil || json.Unmarshal(raw, &decoded) != nil || decoded.V != pos.V || decoded.Revision != pos.Revision || decoded.Correction != "" && decoded.Correction != pos.Correction || decoded.Offset < 0 || decoded.Char < 0 {
			return nil, mcpoauth.ReadError(400, "Invalid transcript cursor. Restart without cursor.")
		}
		pos = decoded
		pos.Correction = row.mcpCorrection
	}
	if pos.Offset > len(segments) || pos.Offset == len(segments) && pos.Char != 0 {
		return nil, mcpoauth.ReadError(400, "Invalid transcript offset")
	}
	if segments != nil {
		card["duration_seconds"] = mcpDuration(row, segments)
	}
	if q.IncludeTranscript {
		// List excerpts use the same whole-conversation labels as literal search.
		return s.mcpFit(card, segments, snippetSpeakers(segments), q, pos, aad)
	}
	speakers := mcpSpeakers(segments, card, q.Participants && segments != nil)
	if q.Outline {
		return mcpOutline(row, card, segments, q.Fields)
	}
	return s.mcpFit(card, segments, speakers, q, pos, aad)
}

func (s *Store) mcpFit(card mcpDoc, segments []mcpDoc, speakers []speakerDisplay, q mcpoauth.ReadQuery, pos transcriptPosition, aad []byte) (mcpDoc, error) {
	for {
		result, err := s.mcpPart(card, segments, speakers, q, pos, aad)
		if err != nil {
			return nil, err
		}
		if mcpSize(result) <= 53000 {
			return result, nil
		}
		if q.Summary || q.MaxSegments == 1 && q.MaxChars == 1 {
			return nil, mcpoauth.ReadError(400, "Response too large. Request fewer fields.")
		}
		q.MaxSegments = max(1, q.MaxSegments/2)
		q.MaxChars = max(1, q.MaxChars/2)
	}
}
func (s *Store) mcpPart(card mcpDoc, segments []mcpDoc, speakers []speakerDisplay, q mcpoauth.ReadQuery, pos transcriptPosition, aad []byte) (mcpDoc, error) {
	var next any
	if !q.Summary {
		page, end, e := mcpSlice(segments, speakers, q, pos)
		if e != nil {
			return nil, e
		}
		setMCPTranscript(card, page, q)
		if end.Offset < len(segments) {
			next, e = s.mcpContinuation(end, aad)
			if e != nil {
				return nil, e
			}
		}
	}
	selected, err := selectMCPFields(card, q.Fields)
	if err != nil {
		return nil, err
	}
	return mcpDoc{"conversation": selected, "total_segments": len(segments), "next_cursor": next, "truncated": next != nil}, nil
}

type speakerDisplay struct{ key, label string }

func mcpSpeakers(segments []mcpDoc, card mcpDoc, include bool) []speakerDisplay {
	seen := map[string]speakerDisplay{}
	people := []string{}
	participants := []mcpDoc{}
	out := make([]speakerDisplay, 0, len(segments))
	for _, seg := range segments {
		person := mcpValue[string](seg["person_id"])
		wearer := seg["is_user"] == true
		identity := fmt.Sprint("speaker:", seg["speaker_id"])
		if person != "" {
			identity = "person:" + person
		}
		if wearer {
			identity = "wearer"
		}
		display, known := seen[identity]
		if !known {
			display = speakerDisplay{fmt.Sprintf("speaker_%d", len(seen)+1), fmt.Sprintf("Speaker %d", len(seen)+1)}
			if wearer {
				display = speakerDisplay{"user", "You"}
			}
			seen[identity] = display
			participant := mcpDoc{"speaker_id": nil, "speaker_key": display.key, "speaker_label": display.label, "person_id": nil, "is_user": wearer}
			if person != "" {
				participant["person_id"] = person
				people = append(people, person)
			}
			if person != "" || wearer || seg["speaker_id"] != nil {
				participants = append(participants, participant)
			}
		}
		out = append(out, display)
	}
	if include {
		slices.Sort(people)
		card["participants_included"] = true
		card["participants"] = participants
		card["person_ids"] = slices.Compact(people)
	}
	return out
}

func mcpSlice(segments []mcpDoc, speakers []speakerDisplay, q mcpoauth.ReadQuery, p transcriptPosition) ([]mcpDoc, transcriptPosition, error) {
	page := []mcpDoc{}
	left := q.MaxChars
	for p.Offset < len(segments) && len(page) < q.MaxSegments && left > 0 {
		seg := segments[p.Offset]
		text := mcpValue[string](seg["text"])
		original := mcpValue[string](seg["original_text"])
		if q.Format == "lines" {
			original = ""
		}
		a, b := []rune(text), []rune(original)
		size := len(a) + len(b)
		if p.Char > size || p.Char > 0 && p.Char == size {
			return nil, p, mcpoauth.ReadError(400, "Invalid transcript position")
		}
		if len(page) > 0 && size-p.Char > left {
			break
		}
		end := min(size, p.Char+left)
		sp := speakers[p.Offset]
		item := mcpDoc{"text": string(a[min(p.Char, len(a)):min(end, len(a))]), "segment_index": p.Offset, "speaker_id": nil, "speaker_key": sp.key, "speaker_label": sp.label}
		copyMCPMetadata(item, seg)
		if original != "" {
			item["original_text"] = string(b[max(0, p.Char-len(a)):max(0, end-len(a))])
		}
		if p.Char > 0 || end < size {
			item["text_offset"] = min(p.Char, len(a))
			item["original_text_offset"] = max(0, p.Char-len(a))
		}
		page = append(page, item)
		left -= end - p.Char
		if end < size {
			p.Char = end
			break
		}
		p.Offset++
		p.Char = 0
	}
	return page, p, nil
}

func mcpLines(page []mcpDoc) string {
	var lines []string
	var previous any
	for _, s := range page {
		text := strings.TrimSpace(mcpValue[string](s["text"]))
		if previous == s["speaker_key"] && len(lines) > 0 {
			lines[len(lines)-1] += " " + text
			continue
		}
		var seconds int
		switch n := s["start"].(type) {
		case float64:
			seconds = int(n)
		case int64:
			seconds = int(n)
		}
		seconds = max(0, seconds)
		lines = append(lines, fmt.Sprintf("[%d:%02d:%02d] %s: %s", seconds/3600, seconds/60%60, seconds%60, s["speaker_label"], text))
		previous = s["speaker_key"]
	}
	return strings.Join(lines, "\n")
}

func setMCPTranscript(card mcpDoc, page []mcpDoc, q mcpoauth.ReadQuery) {
	if q.Format == "lines" {
		card["transcript"] = mcpLines(page)
		card["transcript_range"] = nil
		if len(page) > 0 {
			card["transcript_range"] = []any{page[0]["segment_index"], page[len(page)-1]["segment_index"]}
		}
	} else {
		card["transcript_segments"] = page
	}
}

func copyMCPMetadata(item, seg mcpDoc) {
	for _, key := range []string{"id", "person_id"} {
		if v, ok := seg[key].(string); ok {
			item[key] = v
		}
	}
	item["is_user"] = seg["is_user"] == true
	for _, key := range []string{"start", "end"} {
		switch v := seg[key].(type) {
		case float64:
			item[key] = max(0, v)
		case int64:
			item[key] = max(0, v)
		}
	}
}

func (s *Store) mcpContinuation(end transcriptPosition, aad []byte) (any, error) {
	raw, err := json.Marshal(end)
	if err != nil {
		return nil, err
	}
	sealed, e := s.codec.MCPCursor("", raw, aad)
	if e != nil {
		return nil, e
	}
	return string(sealed), nil
}

func mcpDuration(row storedDetail, segments []mcpDoc) any {
	span := -1.0
	for _, seg := range segments {
		start, okStart := mcpSeconds(seg["start"])
		end, okEnd := mcpSeconds(seg["end"])
		if okStart && okEnd && end >= start && strings.TrimSpace(mcpValue[string](seg["text"])) != "" {
			span = max(span, end)
		}
	}
	if span >= 0 {
		return math.RoundToEven(span)
	}
	if row.StartedAt != nil && row.FinishedAt != nil {
		return math.RoundToEven(max(0, row.FinishedAt.Sub(*row.StartedAt).Seconds()))
	}
	return nil
}

func mcpSeconds(v any) (float64, bool) {
	switch value := v.(type) {
	case int64:
		return float64(value), true
	case float64:
		return value, !math.IsNaN(value) && !math.IsInf(value, 0)
	}
	return 0, false
}
