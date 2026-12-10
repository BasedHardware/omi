package rules

import (
	"encoding/json"
	"math"
	"strconv"
	"strings"
	"unicode"
)

// Request bodies and provider usage payloads arrive as JSON whose shape the caller chose.
// They are decoded with json.Number so that an integer literal and a float literal stay
// distinguishable, exactly as in Python: 64 is an int, 64.0 is not.
//
// The dynamic value types are: nil, bool, string, json.Number, []any, map[string]any.

func parseOne[T ~string](name string, known []T) (T, bool) {
	for _, value := range known {
		if string(value) == name {
			return value, true
		}
	}
	var zero T
	return zero, false
}

// ParseSurface turns a wire name into a surface.
func ParseSurface(name string) (Surface, bool) {
	return parseOne(name, []Surface{OpenAIChatCompletions, AnthropicMessages, OpenAIEmbeddings, OpenRouterSystemOne})
}

// ParseStructuredOutput turns a wire name into a structured-output mode.
func ParseStructuredOutput(name string) (StructuredOutput, bool) {
	return parseOne(name, []StructuredOutput{StructuredNone, JSONObject, JSONSchema})
}

// ParseCredentialMode turns a wire name into a credential mode.
func ParseCredentialMode(name string) (CredentialMode, bool) {
	return parseOne(name, []CredentialMode{OmiPaid, BYOK})
}

// ParseCredentialSource turns a wire name into a credential source.
func ParseCredentialSource(name string) (CredentialSource, bool) {
	return parseOne(name, []CredentialSource{OmiManaged, ServiceForwardedBYOK, InternalKeyReference})
}

// ParseRolloutStage turns a wire name into a rollout stage.
func ParseRolloutStage(name string) (RolloutStage, bool) {
	return parseOne(name, []RolloutStage{StageDisabled, StageShadow, StageCanary, StageActive})
}

// ParseCacheMode turns a wire name into a cache mode.
func ParseCacheMode(name string) (CacheMode, bool) {
	return parseOne(name, []CacheMode{CacheExplicit, CacheImplicit, CacheOff})
}

// ParseDreamMode turns a wire name into a Dream capacity mode.
func ParseDreamMode(name string) (DreamMode, bool) {
	return parseOne(name, []DreamMode{DreamNone, DreamReserved, DreamOnDemand})
}

// ParseBackgroundFlexGate turns a wire name into a background Flex gate.
func ParseBackgroundFlexGate(name string) (BackgroundFlexGate, bool) {
	return parseOne(name, []BackgroundFlexGate{FlexGateNone, FlexGateFlexFirst, FlexGateOutlineSwitch})
}

// ParsePTActionKind turns a wire name into a reserved-capacity action.
func ParsePTActionKind(name string) (PTActionKind, bool) {
	return parseOne(name, []PTActionKind{PTDedicated, PTShared, PTRemap, PTRefuse, PTLuna})
}

// pyTrim is Python's str.strip(): it also strips the four ASCII separators U+001C..U+001F,
// which unicode.IsSpace does not treat as space.
func pyTrim(s string) string {
	return strings.TrimFunc(s, func(r rune) bool { return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f) })
}

// nonBlank reports whether v is a string with a non-space character.
func nonBlank(v any) (string, bool) {
	s, ok := v.(string)
	return s, ok && pyTrim(s) != ""
}

// isIntLiteral reports whether n is written as an integer, which is what makes a JSON
// number an int in Python.
func isIntLiteral(n json.Number) bool {
	s := strings.TrimPrefix(string(n), "-")
	return s != "" && !strings.ContainsFunc(s, func(r rune) bool { return r < '0' || r > '9' })
}

// maxIntDigits keeps an integer literal inside int64.
const maxIntDigits = 18

// asInt returns v as an int64 when v is an integer literal that fits. A boolean is not an
// integer here, as isinstance(True, int) is special-cased throughout the Python gateway.
func asInt(v any) (int64, bool) {
	n, ok := v.(json.Number)
	if !ok || !isIntLiteral(n) || len(strings.TrimPrefix(string(n), "-")) > maxIntDigits {
		return 0, false
	}
	value, err := strconv.ParseInt(string(n), 10, 64)
	return value, err == nil
}

// nonNegativeInt is accounting._nonnegative_int: an int is clamped at zero, a float is
// truncated toward zero and clamped, anything else (a boolean included) is zero.
func nonNegativeInt(v any) int64 {
	n, ok := v.(json.Number)
	if !ok {
		return 0
	}
	if value, isInt := asInt(n); isInt {
		return max(value, 0)
	}
	f, err := n.Float64()
	if err != nil || math.IsNaN(f) || f <= 0 {
		return 0
	}
	if f >= math.MaxInt64 {
		return math.MaxInt64
	}
	return int64(f)
}

// strictNonNegativeInt is Python's `type(v) is int and v >= 0`.
func strictNonNegativeInt(v any) (int64, bool) {
	value, ok := asInt(v)
	return value, ok && value >= 0
}

func asObject(v any) (map[string]any, bool) {
	object, ok := v.(map[string]any)
	return object, ok
}

func asList(v any) ([]any, bool) {
	list, ok := v.([]any)
	return list, ok
}

func asString(v any) (string, bool) {
	text, ok := v.(string)
	return text, ok
}

func trimmedOrEmpty(v any) string {
	if s, ok := v.(string); ok {
		return pyTrim(s)
	}
	return ""
}

func json64(v int64) json.Number {
	return json.Number(strconv.FormatInt(v, 10))
}

// nonZeroNumber reports whether v is a JSON number other than zero.
func nonZeroNumber(v any) bool {
	n, ok := v.(json.Number)
	if !ok {
		return false
	}
	f, err := n.Float64()
	return err != nil || f != 0
}

// field returns object[first] when that key is present (even as null), else object[second]:
// Python's raw.get(first, raw.get(second)).
func field(object map[string]any, first, second string) any {
	if value, present := object[first]; present {
		return value
	}
	return object[second]
}

func hasAny(object map[string]any, keys ...string) bool {
	for _, key := range keys {
		if _, present := object[key]; present {
			return true
		}
	}
	return false
}
