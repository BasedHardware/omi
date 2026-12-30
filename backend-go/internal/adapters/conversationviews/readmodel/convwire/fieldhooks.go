package convwire

import (
	"strings"
	"time"
	"unicode/utf8"
)

// beforeField runs a field's mode='before' validators.
func (e *encoder) beforeField(model, field string, v any) (any, error) {
	switch model + "." + field {
	case "Structured.category":
		if s, ok := v.(string); ok {
			for _, member := range e.schema("Structured").fieldType("category").lits {
				if member == s {
					return s, nil
				}
			}
		}
		if _, ok := v.([]byte); ok {
			return nil, unproven("bytes category")
		}
		return "other", nil
	case "Structured.participants":
		return storedParticipantSource(v), nil
	case "Participant.source":
		if v == "screen" || v == "background" {
			return "transcript", nil
		}
	case "Participant.speaker_bindings":
		return numericBindings(v), nil
	}
	return v, nil
}

// storedParticipantSource is Structured.default_stored_participant_source: a stored participant
// without a source was evidenced by the transcript.
func storedParticipantSource(v any) any {
	items, ok := v.([]any)
	if !ok {
		return v
	}
	out := make([]any, len(items))
	for i, item := range items {
		if p, ok := item.(map[string]any); ok && p["source"] == nil {
			item = with(p, "source", "transcript")
		}
		out[i] = item
	}
	return out
}

// numericBindings is Participant.keep_numeric_bindings: distinct non-negative ints (not
// bools, not floats), in order, at most 8.
func numericBindings(v any) []any {
	items, ok := v.([]any)
	out := []any{}
	if !ok {
		return out
	}
	seen := map[int64]bool{}
	for _, item := range items {
		var n int64
		switch x := item.(type) {
		case int64:
			n = x
		case int:
			n = int64(x)
		default:
			continue
		}
		if n < 0 || seen[n] {
			continue
		}
		seen[n] = true
		out = append(out, n)
	}
	return out[:min(len(out), 8)]
}

func (m *model) fieldType(name string) *typ {
	for i := range m.fields {
		if m.fields[i].name == name {
			t := m.fields[i].t
			for t.kind == kindOptional {
				t = t.elem
			}
			return t
		}
	}
	return &typ{}
}

// beforeValidator runs the BeforeValidators declared in the field's Annotated metadata.
func beforeValidator(t *typ, v any) (any, error) {
	switch t.before {
	case "bound_strip": // client_processing._bound_raw_then_strip
		s, ok := v.(string)
		if !ok {
			return v, nil
		}
		if pyLen(s) > t.boundMax {
			return nil, invalid("string too long")
		}
		s = pyStrip(s)
		if pyLen(s) < t.boundMin {
			return nil, invalid("string too short")
		}
		return s, nil
	case "_reject_numeric_datetime":
		if _, ok := number(v); ok {
			return nil, invalid("numeric datetime")
		}
		return v, nil
	case "_reject_coerced_schema_version":
		switch v.(type) {
		case bool, float64:
			return nil, invalid("coerced schema_version")
		}
		return v, nil
	}
	return nil, unproven("before validator %s", t.before)
}

// afterField runs a field's mode='after' validators.
func afterField(model, field string, v any) (any, error) {
	s, ok := v.(string)
	if !ok {
		return v, nil
	}
	switch model + "." + field {
	case "ConversationPhoto.storage_id":
		s = pyStrip(s)
		if s == "" || strings.ContainsAny(s, `/\`) || strings.HasPrefix(s, "http:") || strings.HasPrefix(s, "https:") {
			return nil, invalid("storage_id must be opaque")
		}
		return s, nil
	case "ConversationPhoto.content_type":
		for i := range len(s) {
			if s[i] >= utf8.RuneSelf {
				return nil, unproven("non-ASCII content_type")
			}
		}
		s = strings.ToLower(pyStrip(s))
		if !strings.HasPrefix(s, "image/") || len(s) > 100 {
			return nil, invalid("content_type must be an image media type")
		}
		return s, nil
	}
	return v, nil
}

// afterModel runs mode='after' model validators and the rest of a custom __init__.
func (e *encoder) afterModel(o *obj) error {
	switch o.m.name {
	case "Conversation":
		apps := asList(o.vals["apps_results"])
		plugins := make([]any, len(apps))
		for i, raw := range apps {
			app := asObj(raw)
			plugins[i] = &obj{
				m:    e.schema("PluginResult"),
				vals: map[string]any{"plugin_id": app.vals["app_id"], "content": app.vals["content"]},
				set:  map[string]bool{"plugin_id": true, "content": true},
			}
		}
		o.vals["plugins_results"] = plugins
		o.vals["processing_memory_id"] = o.vals["processing_conversation_id"]
	case "TranscriptSegment":
		return segmentInit(o)
	case "TaskDue":
		return taskDuePrecision(o)
	case "ProjectedStructure":
		emoji := asString(o.vals["emoji"])
		if emoji == "" || pyStrip(emoji) == "" || emoji == defaultEmoji {
			category := asString(o.vals["category"])
			emoji = categoryEmoji(category)
			if emoji == "" {
				emoji = neutralEmoji
			}
		}
		o.vals["emoji"] = emoji
	}
	return nil
}

// segmentInit is the rest of TranscriptSegment.__init__: the label source projection, a
// generated id (unproven: uuid4) and the speaker id parsed from "SPEAKER_NN".
func segmentInit(o *obj) error {
	o.vals["speaker_label_source"] = projectSource(o.vals["person_id"], o.vals["is_user"],
		o.vals["speaker_label_source"], o.vals["speaker_match_source"])
	if !truthy(o.vals["id"]) {
		return unproven("TranscriptSegment.id: Python generates a random uuid4")
	}
	if o.vals["speaker_id"] != nil {
		return nil
	}
	speaker := asString(o.vals["speaker"])
	o.vals["speaker_id"] = int64(0)
	if speaker == "" {
		return nil
	}
	_, rest, found := strings.Cut(speaker, "_")
	if !found {
		return nil
	}
	n, ok, err := pyInt(rest)
	if err != nil {
		return err
	}
	if ok {
		o.vals["speaker_id"] = n
	}
	return nil
}

// projectSource is models/speaker_label_provenance.project_source without a receipt decision.
func projectSource(personID, isUser, stored, matchSource any) any {
	if !truthy(personID) && !truthy(isUser) {
		return nil
	}
	switch stored {
	case "manual", "auto", "carried":
		return stored
	}
	if truthy(matchSource) {
		return "auto"
	}
	return nil
}

// taskDuePrecision is TaskDue.validate_precision.
func taskDuePrecision(o *obj) error {
	kindValue := asString(o.vals["kind"])
	date, timezone := o.vals["date"], o.vals["timezone"]
	instant := o.vals["instant"]
	switch kindValue {
	case "date":
		if !truthy(date) || !truthy(timezone) || instant != nil {
			return invalid("date due needs a date and timezone, without an instant")
		}
		d := asString(date)
		if parsed, err := time.Parse("2006-01-02", d); err != nil || parsed.Year() < 1 {
			return invalid("due date %q", d)
		}
	case "instant":
		if instant == nil || !truthy(timezone) || date != nil {
			return invalid("instant due needs an instant and timezone")
		}
	default:
		if date != nil || instant != nil {
			return invalid("none/unresolved due cannot carry a date or instant")
		}
	}
	if kindValue == "unresolved" && !truthy(o.vals["reason"]) {
		return invalid("unresolved due needs a reason")
	}
	if tz := asString(timezone); tz != "" {
		if tz == "Local" {
			return invalid("invalid IANA timezone")
		}
		if _, err := time.LoadLocation(tz); err != nil {
			return invalid("invalid IANA timezone")
		}
	}
	return nil
}
