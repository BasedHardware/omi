package convwrite

import (
	"bytes"
	"encoding/json"
	"slices"
	"strconv"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Retired handlers still validate the released request models before returning 404.
func episodeBody(body []byte, wrap bool) []apix.Issue {
	var v any
	if len(body) > 0 && json.Unmarshal(bytes.TrimPrefix(body, []byte{0xef, 0xbb, 0xbf}), &v) != nil {
		v = string(body)
	}
	if v == nil {
		if wrap {
			return nil
		}
		return []apix.Issue{{Type: "missing", Loc: []any{"body"}, Msg: "Field required"}}
	}
	var issues bodyIssues
	m := issues.object(v)
	if m == nil {
		return issues
	}
	if wrap {
		if m["conversation_id"] != nil {
			issues.text(m, "conversation_id", 0)
		}
		return issues
	}
	return validateSpeaker(m)
}
func validateSpeaker(m map[string]any) []apix.Issue {
	var issues bodyIssues
	if m["person_id"] != nil {
		issues.text(m, "person_id", 0)
	}
	owner := issues.flag(m, "is_user")
	selections := []any{}
	if raw, ok := m["selections"]; ok {
		selections = issues.list(raw, 100, "selections")
		for i, s := range selections {
			issues.selection(s, i)
		}
	}
	if m["voice"] != nil {
		issues.voice(m["voice"], "voice")
	}
	issues.flag(m, "whole_recording")
	issues.flag(m, "use_for_speech_training")
	var tap map[string]any
	if m["tapped_line"] != nil {
		tap = issues.object(m["tapped_line"], "tapped_line")
		if tap != nil {
			issues.text(tap, "conversation_id", 200, "tapped_line")
			issues.text(tap, "segment_id", 200, "tapped_line")
		}
	}
	if len(issues) != 0 {
		return issues
	}
	person, hasPerson := m["person_id"].(string)
	var msg string
	switch {
	case (len(selections) > 0) == (m["voice"] != nil):
		msg = "Supply selected lines or one recording voice"
	case owner && hasPerson && person != "":
		msg = "Choose a person or the account owner"
	case tap != nil && !selected(selections, tap):
		msg = "The tapped line must be one of the selected lines"
	default:
		return nil
	}
	return []apix.Issue{{Type: "value_error", Loc: []any{"body"}, Msg: "Value error, " + msg, Input: m, Context: map[string]any{"error": map[string]any{}}}}
}

func selected(rows []any, tap map[string]any) bool {
	for _, row := range rows {
		m, ok := row.(map[string]any)
		if !ok || m["conversation_id"] != tap["conversation_id"] {
			continue
		}
		ids, ok := m["segment_ids"].([]any)
		if ok && slices.Contains(ids, tap["segment_id"]) {
			return true
		}

	}
	return false
}

type bodyIssues []apix.Issue

func (s *bodyIssues) add(kind, msg string, input any, meta map[string]any, path ...any) {
	*s = append(*s, apix.Issue{Type: kind, Msg: msg, Input: input, Context: meta, Loc: append([]any{"body"}, path...)})
}

func (s *bodyIssues) object(v any, path ...any) map[string]any {
	m, ok := v.(map[string]any)
	if !ok {
		s.add("model_attributes_type", "Input should be a valid dictionary or object to extract fields from", v, nil, path...)
	}
	return m
}

func (s *bodyIssues) text(m map[string]any, key string, maxLen int, parent ...any) {
	v, ok := m[key]
	path := append(slices.Clone(parent), key)
	str, isString := v.(string)
	switch {
	case !ok:
		s.add("missing", "Field required", m, nil, path...)
	case !isString:
		s.add("string_type", "Input should be a valid string", v, nil, path...)
	case maxLen > 0 && str == "":
		s.add("string_too_short", "String should have at least 1 character", v, map[string]any{"min_length": 1}, path...)
	case maxLen > 0 && utf8.RuneCountInString(str) > maxLen:
		s.add("string_too_long", "String should have at most "+strconv.Itoa(maxLen)+" characters", v, map[string]any{"max_length": maxLen}, path...)
	}
}

func (s *bodyIssues) flag(m map[string]any, key string) bool {
	v, ok := m[key]
	if !ok {
		return false
	}
	return s.boolean(v, key)
}
func (s *bodyIssues) boolean(v any, key string, tail ...any) bool {
	path := append([]any{key}, tail...)
	switch x := v.(type) {
	case bool:
		return x
	case float64:
		if x == 0 || x == 1 {
			return x == 1
		}
	case string:
		b, err := apix.QueryBool(apix.Input{Query: func(string) []string { return []string{x} }}, key)
		if err == nil {
			return b
		}
	default:
		s.add("bool_type", "Input should be a valid boolean", v, nil, path...)
		return false
	}
	s.add("bool_parsing", "Input should be a valid boolean, unable to interpret input", v, nil, path...)
	return false
}

func (s *bodyIssues) list(v any, maxLen int, path ...any) []any {
	a, ok := v.([]any)
	switch {
	case !ok:
		s.add("list_type", "Input should be a valid list", v, nil, path...)
	case len(a) > maxLen:
		s.add("too_long", "List should have at most "+strconv.Itoa(maxLen)+" items after validation, not "+strconv.Itoa(len(a)), v, map[string]any{"field_type": "List", "max_length": maxLen, "actual_length": len(a)}, path...)
		return nil
	case maxLen == 10000 && len(a) == 0:
		s.add("too_short", "List should have at least 1 item after validation, not 0", v, map[string]any{"field_type": "List", "min_length": 1, "actual_length": 0}, path...)
	}
	return a
}

func (s *bodyIssues) voice(v any, path ...any) {
	if m := s.object(v, path...); m != nil {
		s.text(m, "speaker_id_scope", 256, path...)
		s.text(m, "stream_speaker", 100, path...)
	}
}

func (s *bodyIssues) selection(v any, i int) {
	m := s.object(v, "selections", i)
	if m == nil {
		return
	}
	s.text(m, "conversation_id", 200, "selections", i)
	if ids, ok := m["segment_ids"]; !ok {
		s.add("missing", "Field required", m, nil, "selections", i, "segment_ids")
	} else {
		for j, id := range s.list(ids, 10000, "selections", i, "segment_ids") {
			if _, ok := id.(string); !ok {
				s.add("string_type", "Input should be a valid string", id, nil, "selections", i, "segment_ids", j)
			}
		}
	}
	switch x := m["speaker_id"].(type) {
	case nil, bool:
	case string:
		if _, bad := apix.QueryInt(apix.Input{Query: func(string) []string { return []string{x} }}, "speaker_id"); bad != nil {
			s.add(bad[0].Type, bad[0].Msg, x, nil, "selections", i, "speaker_id")
		}
	case float64:
		if x != float64(int64(x)) {
			s.add("int_from_float", "Input should be a valid integer, got a number with a fractional part", x, nil, "selections", i, "speaker_id")
		}
	default:
		s.add("int_type", "Input should be a valid integer", x, nil, "selections", i, "speaker_id")
	}
	if m["voice"] != nil {
		s.voice(m["voice"], "selections", i, "voice")
	}
}
