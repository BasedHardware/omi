package telemetry

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// decodeJSON decodes one JSON value with numbers kept as written, which is what the rules
// take. On failure it reports the byte offset where decoding stopped.
func decodeJSON(body []byte) (any, int64, bool) {
	decoder := json.NewDecoder(bytes.NewReader(body))
	decoder.UseNumber()
	var value any
	if err := decoder.Decode(&value); err != nil {
		return nil, decoder.InputOffset(), false
	}
	var extra any
	if err := decoder.Decode(&extra); !errors.Is(err, io.EOF) {
		return nil, decoder.InputOffset(), false
	}
	return value, 0, true
}

// model validates a JSON object field by field the way the serving pydantic model does, in
// field order, collecting FastAPI's validation issues instead of stopping at the first.
type model struct {
	loc    []any
	raw    map[string]any
	issues *[]apix.Issue
}

// bodyModel opens the request body as a model. A missing body, a body that is not JSON and
// a body that is not an object are the three refusals FastAPI gives before any field.
func bodyModel(in apix.Input) (model, *apix.Error) {
	missing := apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"}
	if len(bytes.TrimSpace(in.Body)) == 0 {
		return model{}, apix.Invalid(missing)
	}
	value, offset, ok := decodeJSON(in.Body)
	if !ok {
		return model{}, apix.BadJSON(offset)
	}
	if value == nil {
		return model{}, apix.Invalid(missing)
	}
	raw, isObject := value.(map[string]any)
	if !isObject {
		return model{}, apix.Invalid(apix.Issue{
			Type: "model_attributes_type", Loc: []any{"body"},
			Msg: "Input should be a valid dictionary or object to extract fields from", Input: value,
		})
	}
	return model{loc: []any{"body"}, raw: raw, issues: &[]apix.Issue{}}, nil
}

// refusal is the 422 for the issues collected so far, or nil when there are none.
func (m model) refusal() *apix.Error {
	if len(*m.issues) == 0 {
		return nil
	}
	return apix.Invalid(*m.issues...)
}

func (m model) add(kind string, input any, path ...any) {
	loc := append(append([]any{}, m.loc...), path...)
	*m.issues = append(*m.issues, apix.Issue{Type: kind, Loc: loc, Msg: issueMessage(kind), Input: input})
}

// issueMessage is a readable message for an issue type. Clients and the parity oracle
// compare type and loc; pydantic's exact wording carries the allowed values and is not
// reproduced.
func issueMessage(kind string) string {
	switch kind {
	case "missing":
		return "Field required"
	case "bool_type":
		return "Input should be a valid boolean"
	case "bool_parsing":
		return "Input should be a valid boolean, unable to interpret input"
	case "string_type":
		return "Input should be a valid string"
	case "string_too_short", "string_too_long":
		return "String length is outside the allowed range"
	case "enum", "literal_error":
		return "Input is not one of the allowed values"
	case "list_type":
		return "Input should be a valid list"
	case "dict_type":
		return "Input should be a valid dictionary"
	case "model_type":
		return "Input should be a valid dictionary or object"
	case "value_error":
		return "Value error"
	}
	return "Input should be a valid " + strings.SplitN(kind, "_", 2)[0]
}

// presence says how a model treats an absent or null field.
type presence uint8

const (
	// required: absent is "missing"; null is a type error.
	required presence = iota
	// nullable: absent and null both mean none.
	nullable
	// defaulted: absent takes the default; null is a type error.
	defaulted
)

// field returns the raw value to validate, or false when there is nothing to validate.
func (m model) field(name string, p presence) (any, bool) {
	value, present := m.raw[name]
	if !present {
		if p == required {
			m.add("missing", m.raw, name)
		}
		return nil, false
	}
	if value == nil && p == nullable {
		return nil, false
	}
	return value, true
}

// text validates a string with length bounds in code points; maxLen zero means unbounded.
func (m model) text(name string, p presence, minLen, maxLen int) (string, bool) {
	value, ok := m.field(name, p)
	if !ok {
		return "", false
	}
	out, isText := value.(string)
	if !isText {
		m.add("string_type", value, name)
		return "", false
	}
	length := rules.PythonLen(out)
	if length < minLen {
		m.add("string_too_short", value, name)
		v := &(*m.issues)[len(*m.issues)-1]
		v.Msg = "String should have at least " + strconv.Itoa(minLen) + " character"
		if minLen != 1 {
			v.Msg += "s"
		}
		v.Context = map[string]any{"min_length": minLen}
		return "", false
	}
	if maxLen > 0 && length > maxLen {
		m.add("string_too_long", value, name)
		v := &(*m.issues)[len(*m.issues)-1]
		v.Msg = "String should have at most " + strconv.Itoa(maxLen) + " characters"
		v.Context = map[string]any{"max_length": maxLen}
		return "", false
	}
	return out, true
}

// oneOf validates a string against a closed set; kind is "enum" or "literal_error".
func (m model) oneOf(name string, p presence, allowed func(string) bool, kind string) (string, bool) {
	value, ok := m.field(name, p)
	if !ok {
		return "", false
	}
	out, isText := value.(string)
	if !isText || !allowed(out) {
		m.add(kind, value, name)
		return "", false
	}
	return out, true
}

func (m model) boolean(name string, p presence, fallback bool) bool {
	value, ok := m.field(name, p)
	if !ok {
		return fallback
	}
	out, kind := laxBool(value)
	if kind != "" {
		m.add(kind, value, name)
		return fallback
	}
	return out
}

func (m model) integer(name string, p presence, fallback int64) int64 {
	value, ok := m.field(name, p)
	if !ok {
		return fallback
	}
	out, kind := laxInt(value)
	if kind != "" {
		m.add(kind, value, name)
		return fallback
	}
	return out
}

// instant validates an optional datetime; a value with no offset is UTC.
func (m model) instant(name string) *time.Time {
	value, ok := m.field(name, nullable)
	if !ok {
		return nil
	}
	out, kind := laxTime(value)
	if kind != "" {
		m.add(kind, value, name)
		return nil
	}
	return &out
}

// texts validates an optional list of strings. An empty list is a list, not none.
func (m model) texts(name string) []string {
	value, ok := m.field(name, nullable)
	if !ok {
		return nil
	}
	items, isList := value.([]any)
	if !isList {
		m.add("list_type", value, name)
		return nil
	}
	out := make([]string, 0, len(items))
	for index, item := range items {
		text, isText := item.(string)
		if !isText {
			m.add("string_type", item, name, index)
			continue
		}
		out = append(out, text)
	}
	return out
}

func (m model) object(name string, p presence) map[string]any {
	value, ok := m.field(name, p)
	if !ok {
		return nil
	}
	out, isObject := value.(map[string]any)
	if !isObject {
		m.add("dict_type", value, name)
		return nil
	}
	return out
}

// sub opens an optional nested model.
func (m model) sub(name string) (model, bool) {
	value, ok := m.field(name, nullable)
	if !ok {
		return model{}, false
	}
	raw, isObject := value.(map[string]any)
	if !isObject {
		m.add("model_type", value, name)
		return model{}, false
	}
	return model{loc: append(append([]any{}, m.loc...), name), raw: raw, issues: m.issues}, true
}

// laxBool is pydantic's lax boolean for a JSON value: the issue type is "" when it parses.
func laxBool(value any) (bool, string) {
	switch v := value.(type) {
	case bool:
		return v, ""
	case json.Number:
		number, err := strconv.ParseFloat(v.String(), 64)
		switch {
		case err == nil && number == 0:
			return false, ""
		case err == nil && number == 1:
			return true, ""
		case rules.IsIntegerLiteral(v):
			return false, "bool_parsing"
		}
		return false, "bool_type"
	case string:
		switch strings.ToLower(v) {
		case "1", "true", "t", "yes", "y", "on":
			return true, ""
		case "0", "false", "f", "no", "n", "off":
			return false, ""
		}
		return false, "bool_parsing"
	}
	return false, "bool_type"
}

// laxInt is pydantic's lax integer for a JSON value. An integer too large for int64
// saturates: every bound this unit checks refuses it either way.
func laxInt(value any) (int64, string) {
	switch v := value.(type) {
	case bool:
		if v {
			return 1, ""
		}
		return 0, ""
	case json.Number:
		return numberInt(v)
	case string:
		if out, ok := rules.PythonInt(v); ok {
			return out, ""
		}
		number, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
		if err == nil && number == math.Trunc(number) && math.Abs(number) < 1<<62 {
			return int64(number), ""
		}
		return 0, "int_parsing"
	}
	return 0, "int_type"
}

func numberInt(v json.Number) (int64, string) {
	if rules.IsIntegerLiteral(v) {
		out, err := strconv.ParseInt(v.String(), 10, 64)
		if err == nil {
			return out, ""
		}
		if strings.HasPrefix(v.String(), "-") {
			return math.MinInt64, ""
		}
		return math.MaxInt64, ""
	}
	number, err := strconv.ParseFloat(v.String(), 64)
	switch {
	case err != nil || math.Abs(number) >= 1<<63:
		return 0, "int_parsing_size"
	case number != math.Trunc(number):
		return 0, "int_from_float"
	}
	return int64(number), ""
}

// laxTime is pydantic's datetime for a JSON value: ISO text (UTC when it has no offset),
// or Unix seconds as a number or numeric text.
func laxTime(value any) (time.Time, string) {
	switch v := value.(type) {
	case string:
		if at, _, ok := rules.ParseISO(v); ok {
			return at, ""
		}
		if seconds, err := strconv.ParseFloat(v, 64); err == nil {
			return unixTime(seconds)
		}
		return time.Time{}, "datetime_from_date_parsing"
	case json.Number:
		seconds, err := strconv.ParseFloat(v.String(), 64)
		if err != nil {
			return time.Time{}, "datetime_parsing"
		}
		return unixTime(seconds)
	}
	return time.Time{}, "datetime_type"
}

// unixTime reads a number as Unix seconds, or as milliseconds when it is too large to be
// seconds, as pydantic does.
func unixTime(seconds float64) (time.Time, string) {
	if math.IsNaN(seconds) || math.IsInf(seconds, 0) {
		return time.Time{}, "datetime_parsing"
	}
	if math.Abs(seconds) > 2e10 {
		seconds /= 1000
	}
	whole, fraction := math.Modf(seconds)
	return time.Unix(int64(whole), int64(math.Round(fraction*1e6))*1000).UTC(), ""
}

// query validates query parameters the way FastAPI's Query declarations do.
type query struct {
	in     apix.Input
	issues *[]apix.Issue
}

func newQuery(in apix.Input) query { return query{in: in, issues: &[]apix.Issue{}} }

func (q query) refusal() *apix.Error {
	if len(*q.issues) == 0 {
		return nil
	}
	return apix.Invalid(*q.issues...)
}

func (q query) add(kind, name string, input any) {
	*q.issues = append(*q.issues, apix.Issue{Type: kind, Loc: []any{"query", name}, Msg: issueMessage(kind), Input: input})
}

// text returns the last value of a parameter, as FastAPI reads a scalar.
func (q query) text(name string, need bool) (string, bool) {
	values := q.in.Query(name)
	if len(values) == 0 {
		if need {
			q.add("missing", name, nil)
		}
		return "", false
	}
	return values[len(values)-1], true
}

func (q query) integer(name string, need bool, fallback int64) (int64, bool) {
	_, ok := q.text(name, need)
	if !ok {
		return fallback, false
	}
	out, issues := apix.QueryInt(q.in, name)
	if issues != nil {
		*q.issues = append(*q.issues, issues...)
		return fallback, false
	}
	return int64(out), true
}

func (q query) boolean(name string, fallback bool) bool {
	_, ok := q.text(name, false)
	if !ok {
		return fallback
	}
	out, issues := apix.QueryBool(q.in, name)
	if issues != nil {
		*q.issues = append(*q.issues, issues...)
		return fallback
	}
	return out
}
