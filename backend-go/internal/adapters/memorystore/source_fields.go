package memorystore

import (
	"slices"
	"strings"
)

func (f fields) shape(requiredStrings, optionalStrings, lists, ints, optionalInts, flags string) bool {
	return f.required(requiredStrings) &&
		f.check(requiredStrings, false, isString) && f.check(optionalStrings, true, isString) &&
		f.check(lists, false, stringList) && f.check(ints, false, isInteger) &&
		f.check(optionalInts, true, isInteger) && f.check(flags, false, isBoolean)
}

func (f fields) check(names string, nullable bool, valid func(any) bool) bool {
	for name := range strings.FieldsSeq(names) {
		if v, exists := f[name]; exists && (v != nil || !nullable) && !valid(v) {
			return false
		}
	}
	return true
}

func (f fields) required(names string) bool {
	for name := range strings.FieldsSeq(names) {
		if _, ok := f[name]; !ok {
			return false
		}
	}
	return true
}

func (f fields) dateFields(names string, nullable bool) bool {
	return f.check(names, nullable, func(v any) bool { _, ok := date(v); return ok })
}

func (f fields) maps(names string) bool { return f.check(names, false, isMap) }

func (f fields) nonblank(names string) bool {
	return f.check(names, true, func(v any) bool {
		s, ok := v.(string)
		return ok && strings.TrimSpace(s) != ""
	})
}

func (f fields) text(name string) string {
	if v := f.optionalString(name); v != nil {
		return *v
	}
	return ""
}

func (f fields) object(name string) fields {
	if v, ok := f[name].(map[string]any); ok {
		return fields(v)
	}
	return nil
}

func (f fields) optionalString(name string) *string {
	if s, ok := f[name].(string); ok {
		return &s
	}
	return nil
}

func (f fields) enum(name, members string) bool {
	return slices.Contains(strings.Fields(members), f.text(name))
}

func (f fields) defaultEnum(name, members string) bool {
	_, exists := f[name]
	return !exists || f.enum(name, members)
}

func isInteger(v any) bool { _, ok := integer(v); return ok }

func stringList(v any) bool {
	switch list := v.(type) {
	case []string:
		return true
	case []any:
		return slices.IndexFunc(list, func(item any) bool { return !isString(item) }) == -1
	default:
		return false
	}
}

func boolean(v any) (bool, bool) {
	if b, ok := v.(bool); ok {
		return b, true
	}
	switch v := v.(type) {
	case string:
		switch strings.ToLower(v) {
		case "1", "true", "t", "on", "y", "yes":
			return true, true
		case "0", "false", "f", "off", "n", "no":
			return false, true
		}
	case int, int64, float64:
		if n, ok := integer(v); ok && (n == 0 || n == 1) {
			return n == 1, true
		}
	}
	return false, false
}

func isBoolean(v any) bool             { _, ok := boolean(v); return ok }
func (f fields) flag(name string) bool { b, _ := boolean(f[name]); return b }
