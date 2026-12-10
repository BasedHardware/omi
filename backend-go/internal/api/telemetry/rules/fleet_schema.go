package rules

import (
	"bytes"
	"encoding/json"
	"errors"
	"math"
)

// FleetSchema is backend/telemetry/fleet_schema.json prepared the way
// config.fleet_telemetry.validator prepares it. The zero value validates nothing.
type FleetSchema struct {
	root any
}

// ErrFleetSchema means the schema document is not the shape the fleet contract expects.
var ErrFleetSchema = errors.New("rules: fleet schema is malformed")

// ParseFleetSchema decodes the schema and applies the one rewrite Python applies: the
// counter item is the first alternative with event and outcome relaxed to strings, because
// membership is dispatched against the registry before the schema runs.
func ParseFleetSchema(raw []byte) (FleetSchema, error) {
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var root any
	if err := decoder.Decode(&root); err != nil {
		return FleetSchema{}, ErrFleetSchema
	}
	counters, ok := dig(root, "properties", "counters").(map[string]any)
	if !ok {
		return FleetSchema{}, ErrFleetSchema
	}
	alternatives := as[[]any](dig(counters, "items", "oneOf"))
	if len(alternatives) == 0 {
		return FleetSchema{}, ErrFleetSchema
	}
	counter := as[map[string]any](alternatives[0])
	properties, ok := counter["properties"].(map[string]any)
	if !ok {
		return FleetSchema{}, ErrFleetSchema
	}
	properties["event"] = map[string]any{"type": "string"}
	properties["outcome"] = map[string]any{"type": "string"}
	counters["items"] = counter
	return FleetSchema{root: root}, nil
}

func dig(value any, path ...string) any {
	for _, key := range path {
		object, ok := value.(map[string]any)
		if !ok {
			return nil
		}
		value = object[key]
	}
	return value
}

// Valid reports whether a decoded JSON value satisfies the schema.
func (s FleetSchema) Valid(instance any) bool {
	return s.root != nil && schemaValid(s.root, instance)
}

// schemaValid evaluates the JSON Schema 2020-12 keywords the fleet schema uses: type,
// const, enum, minimum, maximum, minLength, maxLength, properties, required,
// additionalProperties, dependentRequired, items, prefixItems, minItems, maxItems,
// contains, allOf, oneOf and if/then. format is an annotation, as in the Python validator.
// TestFleetSchemaUsesOnlyInterpretedKeywords fails if the schema gains another keyword.
func schemaValid(schema any, instance any) bool {
	switch s := schema.(type) {
	case bool:
		return s
	case map[string]any:
		return scalarValid(s, instance) && objectValid(s, instance) && arrayValid(s, instance) &&
			combinatorsValid(s, instance)
	default:
		return false
	}
}

func scalarValid(s map[string]any, instance any) bool {
	if kind, ok := s["type"].(string); ok && !typeValid(kind, instance) {
		return false
	}
	if want, ok := s["const"]; ok && !jsonEqual(want, instance) {
		return false
	}
	if allowed, ok := s["enum"].([]any); ok && !enumValid(allowed, instance) {
		return false
	}
	if number, ok := numeric(instance); ok {
		if low, has := numeric(s["minimum"]); has && number < low {
			return false
		}
		if high, has := numeric(s["maximum"]); has && number > high {
			return false
		}
	}
	if text, ok := instance.(string); ok {
		length := float64(PythonLen(text))
		if low, has := numeric(s["minLength"]); has && length < low {
			return false
		}
		if high, has := numeric(s["maxLength"]); has && length > high {
			return false
		}
	}
	return true
}

func enumValid(allowed []any, instance any) bool {
	for _, candidate := range allowed {
		if jsonEqual(candidate, instance) {
			return true
		}
	}
	return false
}

// typeValid follows the Python jsonschema type checker: a bool is neither integer nor
// number, and a float with no fractional part is an integer.
func typeValid(kind string, instance any) bool {
	switch kind {
	case "object":
		_, ok := instance.(map[string]any)
		return ok
	case "array":
		_, ok := instance.([]any)
		return ok
	case "string":
		_, ok := instance.(string)
		return ok
	case "boolean":
		_, ok := instance.(bool)
		return ok
	case "null":
		return instance == nil
	case "number":
		_, ok := numeric(instance)
		return ok
	case "integer":
		number, ok := numeric(instance)
		return ok && !math.IsInf(number, 0) && number == math.Trunc(number)
	default:
		return false
	}
}

// numeric is the value of a JSON number. A bool is not a number here.
func numeric(value any) (float64, bool) {
	number, ok := value.(json.Number)
	if !ok {
		return 0, false
	}
	parsed, err := number.Float64()
	if err != nil && !math.IsInf(parsed, 0) {
		return 0, false
	}
	return parsed, true
}

// jsonEqual is JSON Schema equality: numbers compare by value, and a bool never equals a
// number. Only scalars occur in the schema's const and enum values.
func jsonEqual(a, b any) bool {
	if left, ok := numeric(a); ok {
		right, isNumber := numeric(b)
		return isNumber && left == right
	}
	switch left := a.(type) {
	case string:
		right, ok := b.(string)
		return ok && left == right
	case bool:
		right, ok := b.(bool)
		return ok && left == right
	case nil:
		return b == nil
	default:
		return false
	}
}

func objectValid(s map[string]any, instance any) bool {
	object, ok := instance.(map[string]any)
	if !ok {
		return true
	}
	properties := as[map[string]any](s["properties"])
	for name, schema := range properties {
		if value, present := object[name]; present && !schemaValid(schema, value) {
			return false
		}
	}
	required := as[[]any](s["required"])
	if !hasAll(object, required) {
		return false
	}
	if additional, has := s["additionalProperties"]; has {
		for name, value := range object {
			if _, declared := properties[name]; !declared && !schemaValid(additional, value) {
				return false
			}
		}
	}
	dependent := as[map[string]any](s["dependentRequired"])
	for name, needs := range dependent {
		if _, present := object[name]; present {
			list := as[[]any](needs)
			if !hasAll(object, list) {
				return false
			}
		}
	}
	return true
}

func hasAll(object map[string]any, names []any) bool {
	for _, name := range names {
		key := as[string](name)
		if _, present := object[key]; !present {
			return false
		}
	}
	return true
}

func arrayValid(s map[string]any, instance any) bool {
	items, ok := instance.([]any)
	if !ok {
		return true
	}
	size := float64(len(items))
	if low, has := numeric(s["minItems"]); has && size < low {
		return false
	}
	if high, has := numeric(s["maxItems"]); has && size > high {
		return false
	}
	prefix := as[[]any](s["prefixItems"])
	for index, item := range items {
		if index < len(prefix) {
			if !schemaValid(prefix[index], item) {
				return false
			}
			continue
		}
		if rest, has := s["items"]; has && !schemaValid(rest, item) {
			return false
		}
	}
	if contains, has := s["contains"]; has {
		found := false
		for _, item := range items {
			found = found || schemaValid(contains, item)
		}
		return found
	}
	return true
}

func combinatorsValid(s map[string]any, instance any) bool {
	all := as[[]any](s["allOf"])
	for _, schema := range all {
		if !schemaValid(schema, instance) {
			return false
		}
	}
	if one, has := s["oneOf"].([]any); has {
		matches := 0
		for _, schema := range one {
			if schemaValid(schema, instance) {
				matches++
			}
		}
		if matches != 1 {
			return false
		}
	}
	if condition, has := s["if"]; has && schemaValid(condition, instance) {
		if then, hasThen := s["then"]; hasThen && !schemaValid(then, instance) {
			return false
		}
	}
	return true
}

// SchemaKeywords lists every keyword that appears in the prepared schema, for the test
// that keeps the interpreter complete.
func (s FleetSchema) SchemaKeywords() []string {
	seen := map[string]bool{}
	collectKeywords(s.root, seen)
	return sortedKeys(seen)
}

func collectKeywords(schema any, seen map[string]bool) {
	object, ok := schema.(map[string]any)
	if !ok {
		return
	}
	for keyword, value := range object {
		seen[keyword] = true
		switch keyword {
		case "properties":
			named := as[map[string]any](value)
			for _, child := range named {
				collectKeywords(child, seen)
			}
		case "allOf", "oneOf", "prefixItems":
			list := as[[]any](value)
			for _, child := range list {
				collectKeywords(child, seen)
			}
		case "items", "contains", "if", "then", "additionalProperties":
			collectKeywords(value, seen)
		}
	}
}
