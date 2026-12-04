package batchcompare

import (
	"cmp"
	"encoding/json"
	"math/big"
	"slices"
	"strconv"
	"strings"
)

type fieldDifference struct{ path, kind string }

// The structural walk follows tools/replay/compare.go. It retains missing vs
// null, ordered arrays, and exact numbers in JSON Pointer paths.
func compareValue(diffs *[]fieldDifference, path string, python, goValue any) {
	switch p := python.(type) {
	case map[string]any:
		if g, ok := goValue.(map[string]any); ok {
			compareObject(diffs, path, p, g)
			return
		}
	case []any:
		if g, ok := goValue.([]any); ok {
			compareArray(diffs, path, p, g)
			return
		}
	case json.Number:
		if g, ok := goValue.(json.Number); ok && equalNumbers(p, g) {
			return
		}
	case string:
		if g, ok := goValue.(string); ok && p == g {
			return
		}
	case bool:
		if g, ok := goValue.(bool); ok && p == g {
			return
		}
	case nil:
		if goValue == nil {
			return
		}
	}
	*diffs = append(*diffs, fieldDifference{path, "different_value"})
}

func compareArray(diffs *[]fieldDifference, path string, python, goValue []any) {
	if path == "/edit/fields_set" {
		compareFieldSet(diffs, path, python, goValue)
		return
	}
	for i := range max(len(python), len(goValue)) {
		child := path + "/" + strconv.Itoa(i)
		switch {
		case i >= len(python):
			*diffs = append(*diffs, fieldDifference{child, "missing_in_python"})
		case i >= len(goValue):
			*diffs = append(*diffs, fieldDifference{child, "missing_in_go"})
		default:
			compareValue(diffs, child, python[i], goValue[i])
		}
	}
}

// A patch's field names are unordered. Keep each missing field strict, but
// report only the pointer to the set so a field name never leaks in a diff.
func compareFieldSet(diffs *[]fieldDifference, path string, python, goValue []any) {
	p := sortedFields(python)
	g := sortedFields(goValue)
	for i, j := 0, 0; i < len(p) || j < len(g); {
		switch {
		case i == len(p) || j < len(g) && cmp.Less(g[j], p[i]):
			*diffs = append(*diffs, fieldDifference{path, "missing_in_python"})
			j++
		case j == len(g) || cmp.Less(p[i], g[j]):
			*diffs = append(*diffs, fieldDifference{path, "missing_in_go"})
			i++
		default:
			i++
			j++
		}
	}
}

func sortedFields(values []any) []string {
	fields := make([]string, len(values))
	for i, value := range values {
		if name, ok := value.(string); ok {
			fields[i] = name
		}
	}
	slices.Sort(fields)
	return fields
}

func equalNumbers(a, b json.Number) bool {
	left, leftOK := new(big.Rat).SetString(a.String())
	right, rightOK := new(big.Rat).SetString(b.String())
	return leftOK && rightOK && left.Cmp(right) == 0
}

func compareObject(diffs *[]fieldDifference, path string, python, goValue map[string]any) {
	keys := make([]string, 0, len(python)+len(goValue))
	for key := range python {
		keys = append(keys, key)
	}
	for key := range goValue {
		if _, ok := python[key]; !ok {
			keys = append(keys, key)
		}
	}
	slices.Sort(keys)
	for _, key := range keys {
		child := path + "/" + escapePointer(key)
		p, pok := python[key]
		g, gok := goValue[key]
		switch {
		case !pok:
			*diffs = append(*diffs, fieldDifference{child, "missing_in_python"})
		case !gok:
			*diffs = append(*diffs, fieldDifference{child, "missing_in_go"})
		default:
			compareValue(diffs, child, p, g)
		}
	}
}

func escapePointer(key string) string {
	return strings.ReplaceAll(strings.ReplaceAll(key, "~", "~0"), "/", "~1")
}
