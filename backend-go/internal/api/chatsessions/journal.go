package chatsessions

import (
	"context"
	"encoding/json"
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Journal checks the current account generation for retired desktop outboxes.
type Journal interface {
	CheckBlocks(context.Context, apix.Call, int64, []Subject, string, string) string
	Acknowledge(context.Context, apix.Call, Acknowledgment) (map[string]any, error)
}

// Acknowledgment retains only the fields Python still acts on.
type Acknowledgment struct {
	Owner, Continuity string
	Generation        int64
	Legacy            bool
}

func journalRoute(store Journal, path string) apix.Route {
	r := route(apix.EffectPureRead, "POST", path, true, func(in apix.Input) (Acknowledgment, *apix.Error) {
		return decodeOutbox(in, strings.HasSuffix(path, "deferrals"), strings.HasPrefix(path, "/v1/"))
	}, store.Acknowledge)
	if path == "/v1/chat/deferrals" {
		r.Policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	}
	return r
}

func decodeOutbox(in apix.Input, deferQuestion, legacy bool) (Acknowledgment, *apix.Error) {
	fields, err := bodyObject(in)
	if err != nil {
		return Acknowledgment{}, err
	}
	var v validation
	r := Acknowledgment{Legacy: legacy}
	v.literal(fields, "source_surface", "main_chat")
	raw := fields["control_generation"]
	switch string(raw) {
	case "":
		v.issue("missing", "body", "control_generation", "Field required", fields)
	case "null":
		v.issue("int_type", "body", "control_generation", "Input should be a valid integer", raw)
	default:
		if n := v.bodyInt(raw, "control_generation", 0, math.MaxInt64); n != nil {
			r.Generation = *n
		}
	}
	r.Owner = v.stableID(fields, "owner_fence")
	if deferQuestion {
		r.Continuity = v.stableID(fields, "continuity_key")
		v.deferral(fields)
	} else {
		v.prompts(fields)
	}
	return r, v.err()
}

func (v *validation) stableID(f map[string]json.RawMessage, k string) string {
	return v.boundedText(f, k, 128, "^[A-Za-z0-9][A-Za-z0-9._:-]*$")
}

func (v *validation) boundedText(f map[string]json.RawMessage, k string, n int, pattern string) string {
	start := len(v.issues)
	p := v.required(f, k, n)
	if p == nil || len(v.issues) > start {
		return ""
	}
	if *p == "" {
		v.issue("string_too_short", "body", k, "String should have at least 1 character", "")
		v.issues[start].Context = map[string]any{"min_length": 1}
	} else if pattern != "" {
		v.pattern(k, *p, pattern)
	}
	return *p
}

func (v *validation) literal(f map[string]json.RawMessage, k string, allowed ...string) string {
	raw := f[k]
	if raw == nil {
		v.issue("missing", "body", k, "Field required", f)
		return ""
	}
	var s string
	if json.Unmarshal(raw, &s) == nil && slices.Contains(allowed, s) {
		return s
	}
	expected := "'" + allowed[0] + "'"
	if len(allowed) > 1 {
		expected = "'" + strings.Join(allowed[:len(allowed)-1], "', '") + "' or '" + allowed[len(allowed)-1] + "'"
	}
	v.issue("literal_error", "body", k, "Input should be "+expected, raw)
	v.issues[len(v.issues)-1].Context = map[string]any{"expected": expected}
	return ""
}

func (v *validation) extras(f map[string]json.RawMessage, allowed ...string) {
	for k, raw := range f {
		if !slices.Contains(allowed, k) {
			v.issue("extra_forbidden", "body", k, "Extra inputs are not permitted", raw)
		}
	}
}

func (v *validation) optionalFlag(f map[string]json.RawMessage, k string) bool {
	if string(f[k]) == "null" {
		v.issue("bool_type", "body", k, "Input should be a valid boolean", nil)
		return false
	}
	start := len(v.issues)
	value := v.bodyStarred(f[k])
	if len(v.issues) > start {
		v.issues[start].Loc[1] = k
	}
	return value != nil && *value
}

func (v *validation) nested(sub validation, path ...any) {
	for _, issue := range sub.issues {
		issue.Loc = append(append([]any{"body"}, path...), issue.Loc[1:]...)
		v.issues = append(v.issues, issue)
	}
}

func (v *validation) valueError(input any, message string) {
	v.issues = append(v.issues, apix.Issue{Type: "value_error", Loc: []any{"body"}, Msg: "Value error, " + message, Input: input, Context: map[string]any{"error": map[string]any{}}})
}

func (v *validation) prompts(f map[string]json.RawMessage) {
	v.optionalFlag(f, "window_foreground")
	v.optionalFlag(f, "initial_page_loaded")
	const cold = "cold_start_sequence_terminal_receipts"
	groups := []string{"receipts", "rejections", "deferrals", cold}
	seen := map[string]string{}
	problem := ""
	for _, group := range groups {
		for i, raw := range v.outboxList(f, group, 0, 16) {
			var sub validation
			id := sub.outcome(raw, group)
			v.nested(sub, group, i)
			if group == cold {
				id = "sequence/" + id
			}
			if prior := seen[id]; prior != "" && problem == "" {
				switch {
				case prior == group:
					problem = map[string]string{"receipts": "materialization receipt intent IDs must be unique", "rejections": "materialization rejection intent IDs must be unique", "deferrals": "materialization deferral intent IDs must be unique", cold: "cold-start terminal receipt sequence IDs must be unique"}[group]
				case group == "rejections":
					problem = "an intent cannot be both acknowledged and rejected"
				default:
					problem = "an intent cannot have more than one materialization outcome"
				}
			}
			seen[id] = group
		}
	}
	v.extras(f, "source_surface", "owner_fence", "control_generation", "window_foreground", "initial_page_loaded", "receipts", "rejections", "deferrals", cold)
	if len(v.issues) == 0 && problem != "" {
		v.valueError(f, problem)
	}
}

func (v *validation) outcome(raw json.RawMessage, group string) string {
	f := v.outboxObject(raw)
	if f == nil {
		return ""
	}
	if group == "cold_start_sequence_terminal_receipts" {
		id := v.stableID(f, "sequence_id")
		v.stableID(f, "receipt_id")
		v.literal(f, "terminal_state", "completed", "abandoned")
		v.extras(f, "sequence_id", "receipt_id", "terminal_state")
		return id
	}
	id := v.stableID(f, "intent_id")
	switch group {
	case "receipts":
		v.stableID(f, "receipt_id")
		v.extras(f, "intent_id", "receipt_id")
	case "rejections":
		v.boundedText(f, "code", 64, "^[a-z0-9_]+$")
		v.optionalString(f, "message", 300)
		v.extras(f, "intent_id", "code", "message")
	case "deferrals":
		v.literal(f, "code", "tail_question", "streaming_tail")
		v.extras(f, "intent_id", "code")
	}
	return id
}

func (v *validation) outboxObject(raw json.RawMessage) map[string]json.RawMessage {
	var f map[string]json.RawMessage
	if json.Unmarshal(raw, &f) != nil || f == nil {
		v.issues = append(v.issues, apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: raw})
		return nil
	}
	return f
}

func (v *validation) outboxList(f map[string]json.RawMessage, key string, minimum, maximum int) []json.RawMessage {
	raw := f[key]
	if raw == nil {
		if minimum > 0 {
			v.issue("missing", "body", key, "Field required", f)
		}
		return nil
	}
	var list []json.RawMessage
	if json.Unmarshal(raw, &list) != nil || list == nil {
		v.issue("list_type", "body", key, "Input should be a valid list", raw)
		return nil
	}
	if len(list) > maximum {
		v.issue("too_long", "body", key, "List should have at most "+strconv.Itoa(maximum)+" items after validation, not "+strconv.Itoa(len(list)), raw)
		v.issues[len(v.issues)-1].Context = map[string]any{"field_type": "List", "max_length": maximum, "actual_length": len(list)}
		return nil
	}
	if len(list) < minimum {
		v.issue("too_short", "body", key, "List should have at least 1 item after validation, not 0", raw)
		v.issues[len(v.issues)-1].Context = map[string]any{"field_type": "List", "min_length": 1, "actual_length": 0}
	}
	return list
}

func (v *validation) subject(f map[string]json.RawMessage) [2]string {
	if f["subject"] == nil {
		v.issue("missing", "body", "subject", "Field required", f)
		return [2]string{}
	}
	var sub validation
	var subject [2]string
	if item := sub.outboxObject(f["subject"]); item != nil {
		subject = [2]string{sub.literal(item, "kind", "task", "goal", "capture", "cold_start"), sub.stableID(item, "id")}
		sub.extras(item, "kind", "id")
	}
	v.nested(sub, "subject")
	return subject
}

func (v *validation) deferral(f map[string]json.RawMessage) {
	subject := v.subject(f)
	var question [2]string
	if f["question"] == nil {
		v.issue("missing", "body", "question", "Field required", f)
	} else {
		var sub validation
		if item := sub.outboxObject(f["question"]); item != nil {
			question = sub.question(item)
		}
		v.nested(sub, "question")
	}
	v.extras(f, "source_surface", "owner_fence", "control_generation", "continuity_key", "subject", "question")
	if len(v.issues) > 0 {
		return
	}
	if subject != question {
		v.valueError(f, "deferral question subject must match the deferred subject")
	} else if subject[0] == "cold_start" {
		v.valueError(f, "cold-start question cards cannot be deferred")
	}
}

func (v *validation) question(f map[string]json.RawMessage) [2]string {
	v.literal(f, "type", "questionCard")
	v.stableID(f, "question_id")
	v.boundedText(f, "text", 300, "")
	subject := v.subject(f)
	deferred := 0
	seen := map[string]bool{}
	options := v.outboxList(f, "options", 1, 4)
	for i, raw := range options {
		var sub validation
		if option := sub.outboxObject(raw); option != nil {
			seen[sub.stableID(option, "option_id")] = true
			sub.boundedText(option, "label", 80, "")
			sub.boundedText(option, "prepared_answer", 500, "")
			if sub.optionalFlag(option, "defer") {
				deferred++
			}
			sub.extras(option, "option_id", "label", "prepared_answer", "defer")
		}
		v.nested(sub, "options", i)
	}
	seq, step := v.sequence(f["cold_start_sequence"])
	v.extras(f, "type", "question_id", "text", "subject", "options", "cold_start_sequence")
	switch {
	case len(v.issues) > 0:
	case len(seen) != len(options):
		v.valueError(f, "question option IDs must be unique")
	case deferred > 1:
		v.valueError(f, "question card may contain at most one defer option")
	case (subject[0] == "cold_start") != (seq != ""):
		v.valueError(f, "cold-start subject and sequence descriptor must be paired")
	case seq != "" && subject[1] != seq:
		v.valueError(f, "cold-start subject must match sequence identity")
	case seq != "" && step != 1:
		v.valueError(f, "server cold-start intent must begin at sequence step one")
	}
	return subject
}

func (v *validation) sequence(raw json.RawMessage) (string, int64) {
	if raw == nil || string(raw) == "null" {
		return "", 0
	}
	var sub validation
	var id string
	var step int64
	if seq := sub.outboxObject(raw); seq != nil {
		id = sub.stableID(seq, "sequence_id")
		if n := sub.bodyInt(seq["step"], "step", 1, 3); n != nil {
			step = *n
		} else if seq["step"] == nil {
			sub.issue("missing", "body", "step", "Field required", seq)
		} else {
			sub.issue("int_type", "body", "step", "Input should be a valid integer", nil)
		}
		sub.extras(seq, "step", "sequence_id")
	}
	v.nested(sub, "cold_start_sequence")
	return id, step
}

func (v *validation) required(fields map[string]json.RawMessage, key string, maxLen int) *string {
	if fields[key] == nil {
		v.issue("missing", "body", key, "Field required", fields)
		return nil
	}
	if string(fields[key]) == "null" {
		v.issue("string_type", "body", key, "Input should be a valid string", nil)
		return nil
	}
	return v.optionalString(fields, key, maxLen)
}

func (v *validation) pattern(name, value, pattern string) {
	if ok, err := regexp.MatchString(pattern, value); err != nil || !ok {
		v.issue("string_pattern_mismatch", "body", name, "String should match pattern '"+pattern+"'", value)
		v.issues[len(v.issues)-1].Context = map[string]any{"pattern": pattern}
	}
}

func (v *validation) bodyInt(raw json.RawMessage, key string, minimum, maximum int64) *int64 {
	if raw == nil || string(raw) == "null" {
		return nil
	}

	value := string(raw)
	switch raw[0] {
	case '"':
		if err := json.Unmarshal(raw, &value); err != nil {
			return nil
		}
	case 't':
		value = "1"
	case 'f':
		value = "0"
	case '{', '[':
		v.issue("int_type", "body", key, "Input should be a valid integer", raw)
		return nil
	default:
		if strings.ContainsAny(value, ".eE") {
			f, err := strconv.ParseFloat(value, 64)
			if err != nil || math.Trunc(f) != f {
				v.issue("int_from_float", "body", key, "Input should be a valid integer, got a number with a fractional part", raw)
				return nil
			}
			value = strconv.FormatFloat(f, 'f', 0, 64)
		}
	}
	value = strings.TrimSpace(value)
	if whole, part, ok := strings.Cut(value, "."); ok && part != "" && strings.Trim(part, "0") == "" {
		value = whole
	}
	n, err := strconv.ParseInt(value, 10, 64)
	switch {
	case err != nil:
		v.issue("int_parsing", "body", key, "Input should be a valid integer, unable to parse string as an integer", raw)
	case n < minimum:
		v.issue("greater_than_equal", "body", key, "Input should be greater than or equal to "+strconv.FormatInt(minimum, 10), raw)
		v.issues[len(v.issues)-1].Context = map[string]any{"ge": minimum}
	case n > maximum:
		v.issue("less_than_equal", "body", key, "Input should be less than or equal to "+strconv.FormatInt(maximum, 10), raw)
		v.issues[len(v.issues)-1].Context = map[string]any{"le": maximum}
	}
	return &n
}
