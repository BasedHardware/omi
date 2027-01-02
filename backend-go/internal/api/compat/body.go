package compat

import (
	"bytes"
	"encoding/json"
	"fmt"
	"slices"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type issues []apix.Issue

func (v *issues) add(loc []any, input any, kind, msg string, ctx object) {
	*v = append(*v, apix.Issue{Type: kind, Loc: loc, Input: input, Msg: msg, Context: ctx})
}

func child(loc []any, key any) []any { return append(slices.Clip(loc), key) }

func tooLong(loc []any, raw string, n int) apix.Issue {
	return apix.Issue{Type: "string_too_long", Loc: loc, Input: raw, Msg: fmt.Sprintf("String should have at most %d characters", n), Context: object{"max_length": n}}
}

func (v *issues) text(m object, loc []any, key string, n int) string {
	x, ok := m[key]
	at := child(loc, key)
	s, str := x.(string)
	switch {
	case n == 0 && x == nil:
		return ""
	case !ok:
		v.add(at, nil, "missing", "Field required", nil)
	case !str:
		v.add(at, x, "string_type", "Input should be a valid string", nil)
	case n > 0 && s == "":
		v.add(at, x, "string_too_short", "String should have at least 1 character", object{"min_length": 1})
	case n > 0 && utf8.RuneCountInString(s) > n:
		*v = append(*v, tooLong(at, s, n))
	}
	return s
}

func (v *issues) model(x any, loc []any) object {
	m, ok := x.(object)
	if !ok {
		v.add(loc, x, "model_attributes_type", "Input should be a valid dictionary or object to extract fields from", nil)
	}
	return m
}

func (v *issues) voice(x any, loc []any) {
	if x == nil {
		return
	}
	if m := v.model(x, loc); m != nil {
		v.text(m, loc, "speaker_id_scope", 256)
		v.text(m, loc, "stream_speaker", 100)
	}
}

func (v *issues) boolean(m object, key string) bool {
	x, ok := m[key]
	if !ok {
		return false
	}
	kind := "bool_type"
	switch val := x.(type) {
	case bool:
		return val
	case string:
		switch strings.ToLower(val) {
		case "1", "true", "t", "yes", "y", "on":
			return true
		case "0", "false", "f", "no", "n", "off":
			return false
		}
		kind = "bool_parsing"
	case float64:
		if val == 0 || val == 1 {
			return val == 1
		}
		if val == float64(int64(val)) {
			kind = "bool_parsing"
		}
	}
	msg := "Input should be a valid boolean"
	if kind == "bool_parsing" {
		msg += ", unable to interpret input"
	}
	v.add([]any{"body", key}, x, kind, msg, nil)
	return false
}

func (v *issues) list(m object, loc []any, key string, limit int) []any {
	x, ok := m[key]
	at := child(loc, key)
	a, isList := x.([]any)
	switch {
	case !ok && key == "selections":
		return nil
	case !ok:
		v.add(at, nil, "missing", "Field required", nil)
	case !isList:
		v.add(at, x, "list_type", "Input should be a valid list", nil)
	case len(a) == 0 && key == "segment_ids":
		v.add(at, x, "too_short", "List should have at least 1 item after validation, not 0", object{"field_type": "List", "min_length": 1, "actual_length": 0})
	case len(a) > limit:
		v.add(at, x, "too_long", fmt.Sprintf("List should have at most %d items after validation, not %d", limit, len(a)), object{"field_type": "List", "max_length": limit, "actual_length": len(a)})
	default:
		return a
	}
	return nil
}

func (v *issues) speakerID(x any, loc []any) {
	switch val := x.(type) {
	case nil, bool:
		return
	case float64:
		if val != float64(int64(val)) {
			v.add(loc, x, "int_from_float", "Input should be a valid integer, got a number with a fractional part", nil)
		}
	case string:
		_, bad := apix.QueryInt(apix.Input{Query: func(string) []string { return []string{val} }}, "speaker_id")
		if len(bad) > 0 {
			bad[0].Loc = loc
			*v = append(*v, bad...)
		}
	default:
		v.add(loc, x, "int_type", "Input should be a valid integer", nil)
	}
}

func (v *issues) selections(m object) map[[2]string]bool {
	selected := map[[2]string]bool{}
	for i, x := range v.list(m, []any{"body"}, "selections", 100) {
		loc := []any{"body", "selections", i}
		row := v.model(x, loc)
		if row == nil {
			continue
		}
		id := v.text(row, loc, "conversation_id", 200)
		for j, item := range v.list(row, loc, "segment_ids", 10000) {
			if s, ok := item.(string); ok {
				selected[[2]string{id, s}] = true
			} else {
				v.add(child(child(loc, "segment_ids"), j), item, "string_type", "Input should be a valid string", nil)
			}
		}
		v.speakerID(row["speaker_id"], child(loc, "speaker_id"))
		v.voice(row["voice"], child(loc, "voice"))
	}
	return selected
}

func bodyIssues(body []byte, required bool) issues {
	var v issues
	var x any
	loc := []any{"body"}
	if len(body) > 0 && json.Unmarshal(bytes.TrimPrefix(body, []byte{0xef, 0xbb, 0xbf}), &x) != nil {
		x = string(body)
	}
	if x == nil {
		if required {
			v.add(loc, nil, "missing", "Field required", nil)
		}
		return v
	}
	m := v.model(x, loc)
	if m == nil {
		return v
	}
	if !required {
		v.text(m, loc, "conversation_id", 0)
		return v
	}
	v.text(m, loc, "person_id", 0)
	user := v.boolean(m, "is_user")
	selected := v.selections(m)
	v.voice(m["voice"], child(loc, "voice"))
	v.boolean(m, "whole_recording")
	v.boolean(m, "use_for_speech_training")
	var tapped [2]string
	if m["tapped_line"] != nil {
		at := child(loc, "tapped_line")
		if t := v.model(m["tapped_line"], at); t != nil {
			tapped[0] = v.text(t, at, "conversation_id", 200)
			tapped[1] = v.text(t, at, "segment_id", 200)

		}
	}
	if len(v) > 0 {
		return v
	}
	msg := ""
	switch {
	case (len(selected) > 0) == (m["voice"] != nil):
		msg = "Supply selected lines or one recording voice"
	case user && m["person_id"] != nil && m["person_id"] != "":
		msg = "Choose a person or the account owner"
	case m["tapped_line"] != nil && !selected[tapped]:
		msg = "The tapped line must be one of the selected lines"
	}
	if msg != "" {
		v.add(loc, x, "value_error", "Value error, "+msg, object{"error": object{}})
	}
	return v
}
