package stagedtasks

import (
	"bytes"
	"encoding/json"
	"errors"
	"math"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ValidStableID reports whether an ID is valid in the Candidate contract.
func ValidStableID(id string) bool {
	const alnum = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
	return len(id) >= 1 && len(id) <= 128 && strings.ContainsRune(alnum, rune(id[0])) &&
		!strings.ContainsFunc(id[1:], func(r rune) bool { return !strings.ContainsRune(alnum+"._:-", r) })
}

type validation []apix.Issue

func (v *validation) add(source, name, kind, message string, input any) {
	loc := []any{source}
	if name != "" {
		loc = append(loc, name)
	}
	*v = append(*v, apix.Issue{Type: kind, Loc: loc, Msg: message, Input: input})
}

func query(in apix.Input, name string) (string, bool) {
	values := in.Query(name)
	if len(values) == 0 {
		return "", false
	}
	return values[len(values)-1], true
}

// IntegerText normalizes Pydantic integer strings without rounding through float64.
// Callers enforce their own range (query bounds or stored int64).
func IntegerText(raw string) (string, string) {
	raw = strings.TrimSpace(raw)
	if matches, err := regexp.MatchString(`^[+-]?[0-9](_?[0-9])*(\.0+)?$`, raw); err != nil || !matches {
		return "", "int_parsing"
	}
	whole, _, _ := strings.Cut(raw, ".")
	whole = strings.ReplaceAll(whole, "_", "")
	if len(strings.TrimLeft(whole, "+-0")) > 4300 {
		return "", "int_parsing_size"
	}
	return whole, ""
}

func parseInt(raw string) (int, string) {
	whole, issue := IntegerText(raw)
	if issue != "" {
		return 0, issue
	}
	n, err := strconv.ParseInt(whole, 10, strconv.IntSize)
	if err != nil && !errors.Is(err, strconv.ErrRange) {
		return 0, "int_parsing"
	}
	return int(n), ""
}

func (v *validation) integer(in apix.Input, name string, fallback, low, high int) int {
	raw, present := query(in, name)
	if !present {
		return fallback
	}
	n, issues := apix.QueryInt(in, name)
	if issues != nil {
		// Python integers may exceed machine size. Preserve the bound error in that case.
		if wide, kind := parseInt(raw); kind != "int_parsing" {
			return v.boundedInt("query", name, raw, wide, kind, low, high)
		}
		*v = append(*v, issues...)
		return 0
	}
	return v.boundedInt("query", name, raw, n, "", low, high)
}

func (v *validation) offset(in apix.Input) int {
	return v.integer(in, "offset", 0, 0, math.MaxInt)
}

func (v *validation) boundedInt(source, name string, input any, n int, kind string, low, high int) int {
	switch {
	case kind != "":
		msg := map[string]string{
			"int_type":         "Input should be a valid integer",
			"int_parsing":      "Input should be a valid integer, unable to parse string as an integer",
			"int_parsing_size": "Unable to parse input string as an integer, exceeded maximum size",
			"int_from_float":   "Input should be a valid integer, got a number with a fractional part",
			"finite_number":    "Input should be a finite number",
		}[kind]
		v.add(source, name, kind, msg, input)
	case n < low:
		v.add(source, name, "greater_than_equal", "Input should be greater than or equal to "+strconv.Itoa(low), input)
		(*v)[len(*v)-1].Context = map[string]any{"ge": low}
	case n > high:
		v.add(source, name, "less_than_equal", "Input should be less than or equal to "+strconv.Itoa(high), input)
		(*v)[len(*v)-1].Context = map[string]any{"le": high}
	}
	return n
}

func (v *validation) length(source, name, value string, maxChars int) {
	switch n := utf8.RuneCountInString(value); {
	case n == 0:
		v.add(source, name, "string_too_short", "String should have at least 1 character", value)
		(*v)[len(*v)-1].Context = map[string]any{"min_length": 1}
	case n > maxChars:
		v.add(source, name, "string_too_long", "String should have at most "+strconv.Itoa(maxChars)+" characters", value)
		(*v)[len(*v)-1].Context = map[string]any{"max_length": maxChars}
	}
}

type inventoryRequest struct {
	After *string
	Limit int
}

func decodeInventory(body []byte) (inventoryRequest, error) {
	request := inventoryRequest{Limit: 500}
	fields, err := inventoryFields(body)
	if err != nil {
		return request, err
	}
	var checks validation

	if raw := fields["after_id"]; raw != nil {
		if after, ok := raw.(string); ok {
			checks.length("body", "after_id", after, 128)
			if len(checks) == 0 && !ValidStableID(after) {
				checks.add("body", "after_id", "string_pattern_mismatch", "String does not match the required ID pattern", after)
			}
			request.After = &after
		} else {
			checks.add("body", "after_id", "string_type", "Input should be a valid string", raw)
		}
	}
	if raw, present := fields["limit"]; present {
		n, kind := bodyInt(raw)
		request.Limit = checks.boundedInt("body", "limit", raw, n, kind, 1, 500)
	}
	extraFields(body, fields, &checks)
	if len(checks) != 0 {
		return request, apix.Invalid(checks...)
	}
	return request, nil
}

func inventoryFields(body []byte) (map[string]any, error) {
	var value any
	if len(body) != 0 {
		decoder := json.NewDecoder(bytes.NewReader(body))
		decoder.UseNumber()
		if err := decoder.Decode(&value); err != nil || !json.Valid(body) {
			offset := len(body)
			if syntax, ok := errors.AsType[*json.SyntaxError](json.Unmarshal(body, &value)); ok &&
				syntax.Error() != "unexpected end of JSON input" {
				offset = int(syntax.Offset) - 1
			}
			return nil, apix.BadJSON(int64(utf8.RuneCount(body[:offset])))
		}
	}
	var checks validation
	if value == nil {
		checks.add("body", "", "missing", "Field required", nil)
		return nil, apix.Invalid(checks...)
	}
	fields, ok := value.(map[string]any)
	if !ok {
		checks.add("body", "", "model_attributes_type", "Input should be a valid dictionary or object to extract fields from", value)
		return nil, apix.Invalid(checks...)
	}
	return fields, nil
}

func bodyInt(raw any) (int, string) {
	switch v := raw.(type) {
	case string:
		return parseInt(v)
	case json.Number:
		if n, err := v.Int64(); err == nil {
			return int(n), ""
		}
		n, err := v.Float64()
		if err != nil || math.IsInf(n, 0) {
			return 0, "finite_number"
		}
		if n != math.Trunc(n) {
			return 0, "int_from_float"
		}
		return int(min(float64(math.MaxInt32), max(float64(math.MinInt32), n))), ""
	case bool:
		if v {
			return 1, ""
		}
		return 0, ""
	default:
		return 0, "int_type"
	}
}

func extraFields(body []byte, fields map[string]any, checks *validation) {
	decoder := json.NewDecoder(bytes.NewReader(body))
	if _, err := decoder.Token(); err != nil {
		return
	}
	for decoder.More() {
		token, err := decoder.Token()
		key, ok := token.(string)
		if err != nil || !ok {
			return
		}
		var raw json.RawMessage
		if err := decoder.Decode(&raw); err != nil {
			return
		}
		value, seen := fields[key]
		if seen && key != "after_id" && key != "limit" {
			checks.add("body", key, "extra_forbidden", "Extra inputs are not permitted", value)
			delete(fields, key)
		}
	}
}
