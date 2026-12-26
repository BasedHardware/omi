package memories

import (
	"maps"
	"math"
	"slices"
	"strconv"
	"strings"
)

// PythonText formats persisted graph arguments and review identifiers as Python str().
func PythonText(value any) string {
	switch v := value.(type) {
	case string:
		return v
	case int64:
		return strconv.FormatInt(v, 10)
	case float64:
		return pythonFloat(v)
	case bool:
		if v {
			return "True"
		}
		return "False"
	case nil:
		return "None"
	case []any:
		values := make([]string, len(v))
		for i, value := range v {
			values[i] = pythonRepr(value)
		}
		return "[" + strings.Join(values, ", ") + "]"
	case map[string]any:
		values := make([]string, 0, len(v))
		for _, key := range slices.Sorted(maps.Keys(v)) {
			values = append(values, pythonRepr(key)+": "+pythonRepr(v[key]))
		}
		return "{" + strings.Join(values, ", ") + "}"
	default:
		return ""
	}
}

func pythonRepr(value any) string {
	if text, ok := value.(string); ok {
		quote := "'"
		if strings.Contains(text, "'") && !strings.Contains(text, `"`) {
			quote = `"`
		}
		escaped := strings.NewReplacer(`\`, `\\`, quote, `\`+quote, "\n", `\n`, "\r", `\r`, "\t", `\t`).Replace(text)
		return quote + escaped + quote
	}
	return PythonText(value)
}

func pythonFloat(v float64) string {
	format := byte('f')
	if abs := math.Abs(v); abs != 0 && (abs < 1e-4 || abs >= 1e16) {
		format = 'e'
	}
	s := strconv.FormatFloat(v, format, -1, 64)
	if format == 'f' && !strings.Contains(s, ".") {
		return s + ".0"
	}
	return s
}
