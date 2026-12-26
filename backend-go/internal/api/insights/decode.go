package insights

import (
	"encoding/json"
	"errors"
	"math"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func issue(kind, where, name string, value any) apix.Issue {
	loc := []any{where}
	if name != "" {
		loc = append(loc, name)
	}
	message := map[string]string{
		"missing": "Field required", "string_type": "Input should be a valid string",
		"string_too_short":      "String should have at least 1 character",
		"bool_parsing":          "Input should be a valid boolean, unable to interpret input",
		"bool_type":             "Input should be a valid boolean",
		"int_parsing":           "Input should be a valid integer, unable to parse string as an integer",
		"float_parsing":         "Input should be a valid number, unable to parse string as a number",
		"float_type":            "Input should be a valid number",
		"model_attributes_type": "Input should be a valid dictionary or object to extract fields from",
	}[kind]
	return apix.Issue{Type: kind, Loc: loc, Msg: message, Input: value}
}

func bodyObject(raw []byte) (map[string]any, *apix.Error) {
	if len(raw) == 0 || strings.TrimSpace(string(raw)) == "null" {
		return nil, apix.Invalid(issue("missing", "body", "", nil))
	}
	var value any
	if err := json.Unmarshal(raw, &value); err != nil {
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
			offset := max(0, syntax.Offset-1)
			if syntax.Error() == "unexpected end of JSON input" {
				offset = int64(utf8.RuneCount(raw))
			}
			return nil, apix.BadJSON(offset)
		}
		return nil, apix.Invalid(issue("model_attributes_type", "body", "", nil))
	}
	object, ok := value.(map[string]any)
	if !ok {
		return nil, apix.Invalid(issue("model_attributes_type", "body", "", value))
	}
	return object, nil
}

// Python str.strip also treats the four ASCII information separators as whitespace.
func strip(value string) string {
	return strings.TrimFunc(value, func(r rune) bool {
		return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f)
	})
}

func decodeDraft(in apix.Input) (AdviceDraft, *apix.Error) {
	out := AdviceDraft{Confidence: 0.5}
	fields, err := bodyObject(in.Body)
	if err != nil {
		return out, err
	}
	var violations []apix.Issue
	var content, category *string
	for _, spec := range []struct {
		name string
		max  int
		dst  **string
	}{
		{"content", 10000, &content}, {"category", 100, &category},
		{"reasoning", 5000, &out.Reasoning}, {"source_app", 200, &out.SourceApp},
		{"confidence", 0, nil}, {"context_summary", 5000, &out.ContextSummary},
		{"current_activity", 500, &out.CurrentActivity},
	} {
		raw, exists := fields[spec.name]
		var invalid *apix.Issue
		if spec.dst == nil {
			if exists {
				out.Confidence, invalid = decodeConfidence(raw)
			}
		} else {
			*spec.dst, invalid = decodeAdviceText(spec.name, spec.max, raw, exists)
		}
		if invalid != nil {
			violations = append(violations, *invalid)
		}
	}
	if len(violations) > 0 {
		return out, apix.Invalid(violations...)
	}
	out.Content = strip(*content)
	if out.Content == "" {
		return out, Refuse(400, Invalid, "content cannot be empty or whitespace only")
	}
	out.Category = "other"
	if category != nil && *category != "" {
		out.Category = *category
	}
	return out, nil
}

func decodeConfidence(raw any) (float64, *apix.Issue) {
	v, valid := number(raw)
	if !valid {
		kind := "float_type"
		if _, ok := raw.(string); ok {
			kind = "float_parsing"
		}
		i := issue(kind, "body", "confidence", raw)
		return 0, &i
	}
	if v < 0 || v > 1 {
		i := floatBound("body", "confidence", raw, 0, 1, v < 0)
		return 0, &i
	}
	return v, nil
}

func decodeAdviceText(name string, maximum int, raw any, exists bool) (*string, *apix.Issue) {
	required := name == "content"
	value, ok := raw.(string)
	var invalid apix.Issue
	switch {
	case required && !exists:
		invalid = issue("missing", "body", name, nil)
	case !required && raw == nil:
		return nil, nil
	case !ok:
		invalid = issue("string_type", "body", name, raw)
	case required && value == "":
		invalid = issue("string_too_short", "body", name, raw)
		invalid.Context = map[string]any{"min_length": 1}
	case utf8.RuneCountInString(value) > maximum:
		invalid = issue("string_too_long", "body", name, raw)
		invalid.Context = map[string]any{"max_length": maximum}
		invalid.Msg = "String should have at most " + strconv.Itoa(maximum) + " characters"
	default:
		return &value, nil
	}
	return nil, &invalid
}

func number(raw any) (float64, bool) {
	switch v := raw.(type) {
	case float64:
		return v, !math.IsNaN(v) && !math.IsInf(v, 0)
	case string:
		n, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
		return n, err == nil && !math.IsNaN(n) && !math.IsInf(n, 0)
	case bool:
		if v {
			return 1, true
		}
		return 0, true
	default:
		return 0, false
	}
}

func boolean(raw any) (bool, bool) {
	switch v := raw.(type) {
	case bool:
		return v, true
	case float64:
		return v == 1, v == 0 || v == 1
	case string:
		switch strings.ToLower(v) {
		case "1", "true", "t", "on", "yes", "y":
			return true, true
		case "0", "false", "f", "off", "no", "n":
			return false, true
		}
	}
	return false, false
}

func decodePatch(in apix.Input) (AdvicePatch, *apix.Error) {
	var out AdvicePatch
	fields, err := bodyObject(in.Body)
	if err != nil {
		return out, err
	}
	var violations []apix.Issue
	for _, field := range []struct {
		name string
		dst  **bool
	}{{"is_read", &out.IsRead}, {"is_dismissed", &out.IsDismissed}} {
		raw := fields[field.name]
		if raw == nil {
			continue
		}
		v, ok := boolean(raw)
		if ok {
			*field.dst = &v
			continue
		}
		kind := "bool_type"
		switch raw.(type) {
		case string, float64:
			kind = "bool_parsing"
		}
		violations = append(violations, issue(kind, "body", field.name, raw))
	}
	if len(violations) > 0 {
		return out, apix.Invalid(violations...)
	}
	out.ID, err = decodeAdviceID(in)
	if err != nil {
		return out, err
	}
	if out.IsRead == nil && out.IsDismissed == nil {
		return out, Refuse(400, Invalid, "At least one of is_read or is_dismissed is required")
	}
	return out, nil
}

func decodeAdviceID(in apix.Input) (string, *apix.Error) {
	id := strip(in.Path("advice_id"))
	if id == "" {
		return "", Refuse(400, Invalid, "Valid advice_id is required")
	}
	if strings.Contains(id, "/") {
		return "", Refuse(404, Missing, "Advice not found")
	}
	return id, nil
}

func query(in apix.Input, name string) (string, bool) {
	values := in.Query(name)
	if len(values) == 0 {
		return "", false
	}
	return values[len(values)-1], true
}

func bound(where, name string, raw any, lower, upper int, below bool) apix.Issue {
	kind, message, limit, key := "less_than_equal", "Input should be less than or equal to ", upper, "le"
	if below {
		kind, message, limit, key = "greater_than_equal", "Input should be greater than or equal to ", lower, "ge"
	}
	i := issue(kind, where, name, raw)
	i.Msg = message + strconv.Itoa(limit)
	// Pydantic reports the bound it checked: {"ctx": {"ge": 1}}.
	i.Context = map[string]any{key: limit}
	return i
}

// floatBound is bound for a float field (Field(ge=0.0, le=1.0)): Pydantic prints the bound
// as a float, in the message and in ctx.
func floatBound(where, name string, raw any, lower, upper int, below bool) apix.Issue {
	i := bound(where, name, raw, lower, upper, below)
	key, limit := "le", upper
	if below {
		key, limit = "ge", lower
	}
	i.Msg += ".0"
	i.Context = map[string]any{key: apix.Float(limit)}
	return i
}

func intQuery(in apix.Input, name string, fallback, lower, upper int) (int, *apix.Issue) {
	raw, set := query(in, name)
	if !set {
		return fallback, nil
	}
	n, issues := apix.QueryInt(in, name)
	if issues != nil {
		return 0, &issues[0]
	}
	if n < lower || n > upper {
		b := bound("query", name, raw, lower, upper, n < lower)
		return n, &b
	}
	return n, nil
}

func decodeAdviceQuery(in apix.Input) (AdviceQuery, *apix.Error) {
	limit, limitIssue := intQuery(in, "limit", 100, 1, 1000)
	offset, offsetIssue := intQuery(in, "offset", 0, 0, math.MaxInt)
	category, _ := query(in, "category")
	out := AdviceQuery{Limit: limit, Offset: offset, Category: category}
	var violations []apix.Issue
	for _, i := range []*apix.Issue{limitIssue, offsetIssue} {
		if i != nil {
			violations = append(violations, *i)
		}
	}
	if len(in.Query("include_dismissed")) > 0 {
		value, issues := apix.QueryBool(in, "include_dismissed")
		out.IncludeDismissed = value
		violations = append(violations, issues...)
	}
	if len(violations) > 0 {
		return out, apix.Invalid(violations...)
	}
	return out, nil
}

func decodeYear(in apix.Input) (int, *apix.Error) {
	n, issues := apix.QueryInt(apix.Input{Query: func(key string) []string { return []string{in.Path(key)} }}, "year")
	if issues != nil {
		issues[0].Loc[0] = "path"
		return 0, apix.Invalid(issues...)
	}
	if n != 2025 {
		return 0, Refuse(400, Invalid, "Only year 2025 is currently supported")
	}
	return n, nil
}

func decodeGraph(in apix.Input) (GraphQuery, *apix.Error) {
	n, i := intQuery(in, "limit", 200, 1, 500)
	if i != nil {
		return GraphQuery{}, apix.Invalid(*i)
	}
	out := GraphQuery{Limit: n}
	if cursor, set := query(in, "cursor"); set {
		if strip(cursor) == "" {
			return out, Refuse(400, Invalid, "invalid_or_stale_cursor")
		}
		out.Cursor = &cursor
	}
	return out, nil
}
