package goalstore

import (
	"fmt"
	"maps"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf16"

	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
)

// Python's receipt hash uses sorted, compact JSON with ASCII escapes and default=str.
func requestHash(data goals.Document) string {
	var b strings.Builder
	appendPythonJSON(&b, data)
	return digest(b.String())
}

func appendPythonJSON(b *strings.Builder, value any) {
	switch v := value.(type) {
	case goals.Document:
		b.WriteByte('{')
		for i, key := range slices.Sorted(maps.Keys(v)) {
			if i != 0 {
				b.WriteByte(',')
			}
			appendPythonString(b, key)
			b.WriteByte(':')
			appendPythonJSON(b, v[key])
		}
		b.WriteByte('}')
	case []any:
		b.WriteByte('[')
		for i, item := range v {
			if i != 0 {
				b.WriteByte(',')
			}
			appendPythonJSON(b, item)
		}
		b.WriteByte(']')
	case string:
		appendPythonString(b, v)
	case time.Time:
		format := "2006-01-02 15:04:05"
		if v.Nanosecond() != 0 {
			format += ".000000"
		}
		appendPythonString(b, v.Format(format+"-07:00"))
	case float64:
		b.WriteString(pythonFloat(v))
	case int64:
		b.WriteString(strconv.FormatInt(v, 10))
	case bool:
		b.WriteString(strconv.FormatBool(v))
	case nil:
		b.WriteString("null")
	default:
		fmt.Fprint(b, v)
	}
}

func pythonFloat(v float64) string {
	format := byte('f')
	if abs := max(v, -v); abs != 0 && (abs < 1e-4 || abs >= 1e16) {
		format = 'e'
	}
	s := strconv.FormatFloat(v, format, -1, 64)
	if format == 'f' && !strings.Contains(s, ".") {
		s += ".0"
	}
	return s
}

func appendPythonString(b *strings.Builder, value string) {
	b.WriteByte('"')
	for _, r := range value {
		switch r {
		case '"', '\\':
			b.WriteByte('\\')
			b.WriteRune(r)
		case '\b':
			b.WriteString(`\b`)
		case '\f':
			b.WriteString(`\f`)
		case '\n':
			b.WriteString(`\n`)
		case '\r':
			b.WriteString(`\r`)
		case '\t':
			b.WriteString(`\t`)
		default:
			switch {
			case r >= 32 && r < 127:
				b.WriteRune(r)
			case r <= 0xffff:
				fmt.Fprintf(b, `\u%04x`, r)
			default:
				hi, lo := utf16.EncodeRune(r)
				fmt.Fprintf(b, `\u%04x\u%04x`, hi, lo)
			}
		}
	}
	b.WriteByte('"')
}
