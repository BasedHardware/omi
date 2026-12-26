package devapistore

import (
	"encoding/json"
	"math"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

type kind uint8

const (
	kText kind = iota
	kInt
	kFloat
	kBool
	kTime
	kTextList
	kModels
	kModel
)

// field is one Pydantic field: its type, whether None is accepted, and the default an
// absent key takes (nil is Python's None).
type field struct {
	name     string
	kind     kind
	sub      []field
	required bool // None and absence are refused
	fallback any  // a non-nil default; None is then refused too
}

func opt(name string, k kind) field { return field{name: name, kind: k} }

func models(name string, sub ...field) field { return field{name: name, kind: kModels, sub: sub} }

// The models of backend/models/daily_summary.py:9-106 and LearnedMemoryRef
// (models/daily_summary_payload.py:57-70), in declaration order.
var (
	hourModel  = []field{opt("hour", kTime), opt("minutes", kInt)}
	statsModel = []field{
		opt("total_conversations", kInt), opt("total_duration_minutes", kInt), opt("action_items_count", kInt),
		opt("memories_created", kInt), opt("action_items_created", kInt), opt("watching_minutes", kInt),
		opt("proactive_moments", kInt), opt("memories_learned_count", kInt), opt("summarized_conversations", kInt),
		{name: "watching_minutes_unit", kind: kText, fallback: "minutes"}, opt("watching_minutes_basis", kText),
		opt("watching_coverage", kText), opt("reported_device_watching_minutes", kInt), models("watching_by_hour", hourModel...),
	}
	recapModel = []field{
		opt("id", kText), opt("date", kText), opt("created_at", kTime), opt("headline", kText), opt("overview", kText),
		opt("day_emoji", kText), opt("visibility", kText), {name: "stats", kind: kModel, sub: statsModel},
		models("highlights", opt("topic", kText), opt("emoji", kText), opt("summary", kText), opt("conversation_ids", kTextList)),
		models("action_items", opt("description", kText), opt("priority", kText), opt("source_conversation_id", kText), opt("completed", kBool)),
		models("unresolved_questions", opt("question", kText), opt("conversation_id", kText)),
		models("decisions_made", opt("decision", kText), opt("conversation_id", kText)),
		models("knowledge_nuggets", opt("insight", kText), opt("conversation_id", kText)),
		{name: "memories_learned", kind: kModels, fallback: []any{}, sub: []field{
			{name: "memory_id", kind: kText, required: true}, {name: "content", kind: kText, required: true},
			{name: "category", kind: kText, fallback: ""}, opt("captured_at", kTime),
		}},
		models("locations", opt("latitude", kFloat), opt("longitude", kFloat), opt("address", kText),
			opt("conversation_id", kText), opt("time", kText)),
		opt("window_start", kTime), opt("window_end", kTime),
		models("conversation_refs", opt("id", kText), opt("title", kText), opt("emoji", kText), opt("started_at", kTime),
			opt("duration_seconds", kInt)),
	}
)

// recapExtras are the stored top-level fields outside the model that Python returns
// (DailySummaryResponse allows extra fields) and that a developer can use. Every other stored
// field is internal and left out; see the package README.
var recapExtras = []string{
	"status", "generated_at", "read_contract_version", "coverage_basis", "window_basis", "covers_until",
	"action_items_coverage", "memories_learned_coverage", "memories_learned_count",
}

// summary validates a stored recap as require_daily_summary does
// (backend/utils/daily_summary_validation.py:21-30) and returns DailySummaryResponse's dump with
// the usable extra fields. false is Python's DailySummaryUnavailable.
func summary(row developer.Document) (developer.Document, bool) {
	out, ok := validModel(row, recapModel)
	if !ok {
		return nil, false
	}
	for _, name := range recapExtras {
		if value, present := row[name]; present {
			out[name] = extraValue(value)
		}
	}
	if _, err := json.Marshal(out); err != nil {
		return nil, false
	}
	return out, true
}

func validModel(row map[string]any, fields []field) (developer.Document, bool) {
	out := make(developer.Document, len(fields))
	for _, f := range fields {
		raw, present := row[f.name]
		if !present {
			if f.required {
				return nil, false
			}
			out[f.name] = f.fallback
			continue
		}
		if raw == nil {
			if f.required || f.fallback != nil {
				return nil, false
			}
			out[f.name] = nil
			continue
		}
		value, ok := lax(raw, f)
		if !ok {
			return nil, false
		}
		out[f.name] = value
	}
	return out, true
}

// lax is Pydantic's lax-mode conversion for each field type.
func lax(raw any, f field) (any, bool) {
	switch f.kind {
	case kText:
		text, ok := raw.(string)
		return text, ok
	case kInt:
		if _, isBool := raw.(bool); isBool {
			n, ok := pyvalue.Int64(raw)
			return n, ok
		}
		if v, ok := raw.(float64); ok && (math.IsInf(v, 0) || math.IsNaN(v)) {
			return nil, false
		}
		if text, ok := raw.(string); ok {
			return intText(text)
		}
		n, ok := pyvalue.Int64(raw)
		return n, ok
	case kFloat:
		switch v := raw.(type) {
		case bool:
			if v {
				return apix.Float(1), true
			}
			return apix.Float(0), true
		case float64:
			return apix.Float(v), true
		case int64:
			return apix.Float(float64(v)), true
		case string:
			n, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
			return apix.Float(n), err == nil
		}
		return nil, false
	case kBool:
		v, ok := pyvalue.ParseBool(raw)
		return v, ok
	case kTime:
		return laxTime(raw)
	case kTextList:
		items, ok := raw.([]any)
		if !ok {
			return nil, false
		}
		for _, item := range items {
			if _, ok := item.(string); !ok {
				return nil, false
			}
		}
		return items, true
	case kModel:
		row, ok := raw.(map[string]any)
		if !ok {
			return nil, false
		}
		return validModel(row, f.sub)
	case kModels:
		items, ok := raw.([]any)
		if !ok {
			return nil, false
		}
		out := make([]any, 0, len(items))
		for _, item := range items {
			row, ok := item.(map[string]any)
			if !ok {
				return nil, false
			}
			value, valid := validModel(row, f.sub)
			if !valid {
				return nil, false
			}
			out = append(out, value)
		}
		return out, true
	}
	return nil, false
}

func laxTime(raw any) (any, bool) {
	switch v := raw.(type) {
	case time.Time:
		return pyvalue.DateTime(v, false), true
	case string:
		if seconds, err := strconv.ParseFloat(v, 64); err == nil {
			stamp, ok := pyvalue.Epoch(seconds)
			return pyvalue.DateTime(stamp, false), ok
		}
		stamp, naive, ok := pyvalue.ParseStoredTime(v)
		if !ok {
			return nil, false
		}
		return pyvalue.DateTime(stamp, naive), true
	case int64:
		stamp, ok := pyvalue.Epoch(float64(v))
		return pyvalue.DateTime(stamp, false), ok
	case float64:
		stamp, ok := pyvalue.Epoch(v)
		return pyvalue.DateTime(stamp, false), ok
	}
	return nil, false
}

// extraValue is an extra field's JSON dump: values as stored, timestamps in Pydantic's form.
func extraValue(value any) any {
	switch v := value.(type) {
	case time.Time:
		return pyvalue.DateTime(v, false)
	case float64:
		if math.IsNaN(v) || math.IsInf(v, 0) {
			return nil
		}
		return apix.Float(v)
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = extraValue(item)
		}
		return out
	case map[string]any:
		out := make(map[string]any, len(v))
		for k, item := range v {
			out[k] = extraValue(item)
		}
		return out
	}
	return value
}

// pydanticInt is the text Pydantic's lax int accepts: an optional sign, digits with single
// underscores between them, then optionally a point and zeros, inside Unicode whitespace.
var pydanticInt = regexp.MustCompile(`^([+-]?)([0-9]+(?:_[0-9]+)*)(?:\.0+)?$`)

// intText is that conversion. A value past int64 stays exact, as Python's int does.
func intText(text string) (any, bool) {
	m := pydanticInt.FindStringSubmatch(strings.TrimSpace(text))
	if m == nil {
		return nil, false
	}
	digits := strings.TrimLeft(strings.ReplaceAll(m[2], "_", ""), "0")
	if digits == "" {
		return int64(0), true
	}
	if n, err := strconv.ParseInt(m[1]+digits, 10, 64); err == nil {
		return n, true
	}
	return json.Number(strings.TrimPrefix(m[1], "+") + digits), true
}
