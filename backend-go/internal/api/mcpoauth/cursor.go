package mcpoauth

import (
	"bytes"
	"encoding/json"
	"fmt"
	"strings"
	"time"
	"unicode/utf16"
)

// CursorJSON matches json.dumps(sort_keys=True, separators=(',', ':')).
// Python escapes non-ASCII code points and leaves printable HTML literal.
// Only cursor claims and filter values go through this encoder.
func CursorJSON(v any) ([]byte, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return nil, err
	}
	var out strings.Builder
	for _, r := range strings.TrimSuffix(buf.String(), "\n") {
		switch {
		case r < 127:
			out.WriteRune(r)
		case r <= 0xffff:
			fmt.Fprintf(&out, `\u%04x`, r)
		default:
			hi, lo := utf16.EncodeRune(r)
			fmt.Fprintf(&out, `\u%04x\u%04x`, hi, lo)
		}
	}
	return []byte(out.String()), nil
}

// ISOStamp is Python datetime.isoformat(), including a non-UTC input offset.
func ISOStamp(t *time.Time) any {
	if t == nil {
		return nil
	}
	return ISOTime(*t)
}

// ISOTime preserves microsecond precision on a required timestamp.
func ISOTime(t time.Time) string {
	layout := "2006-01-02T15:04:05"
	if t.Nanosecond()/1000 != 0 {
		layout += ".000000"
	}
	return t.Format(layout + "-07:00")
}

// CursorOffset accepts integers only, matching Python's offset_position.
func CursorOffset(pos map[string]any) (int, error) {
	v, ok := pos["offset"].(json.Number)
	n, err := v.Int64()
	if !ok || err != nil || n < 0 || n > 100000 {
		return 0, ReadError(400, "Invalid cursor")
	}
	return int(n), nil
}
