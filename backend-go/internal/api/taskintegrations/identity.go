package taskintegrations

import (
	"crypto/sha256"
	"encoding/hex"
	"maps"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf16"
)

// StableID derives the same document ID as Python's _stable_id.
func StableID(prefix string, parts ...string) string {
	hash := sha256.Sum256([]byte(strings.Join(parts, "\x1f")))
	return prefix + "_" + hex.EncodeToString(hash[:16])
}

// RequestHash hashes the normalized Python model, including default and null fields.
func RequestHash(doc Document) string {
	var encoding strings.Builder
	appendPythonJSON(&encoding, doc)
	hash := sha256.Sum256([]byte(encoding.String()))
	return hex.EncodeToString(hash[:])
}

func appendPythonJSON(out *strings.Builder, value any) {
	switch v := value.(type) {
	case Document:
		out.WriteByte('{')
		for i, key := range slices.Sorted(maps.Keys(v)) {
			if i != 0 {
				out.WriteByte(',')
			}
			appendASCIIString(out, key)
			out.WriteByte(':')
			appendPythonJSON(out, v[key])
		}
		out.WriteByte('}')
	case []any:
		out.WriteByte('[')
		for i, item := range v {
			if i != 0 {
				out.WriteByte(',')
			}
			appendPythonJSON(out, item)
		}
		out.WriteByte(']')
	case string:
		appendASCIIString(out, v)
	case time.Time:
		appendASCIIString(out, formatTime(v))
	case float64:
		out.WriteString(pythonFloat(v))
	case int64:
		out.WriteString(strconv.FormatInt(v, 10))
	case bool:
		out.WriteString(strconv.FormatBool(v))
	case nil:
		out.WriteString("null")
	}
}

func appendASCIIString(out *strings.Builder, value string) {
	const hexDigits = "0123456789abcdef"
	out.WriteByte('"')
	for _, char := range utf16.Encode([]rune(value)) {
		switch char {
		case '"', '\\':
			out.WriteByte('\\')
			out.WriteByte(byte(char))
		case '\b':
			out.WriteString(`\b`)
		case '\t':
			out.WriteString(`\t`)
		case '\n':
			out.WriteString(`\n`)
		case '\f':
			out.WriteString(`\f`)
		case '\r':
			out.WriteString(`\r`)
		default:
			if char >= 32 && char <= 126 {
				out.WriteByte(byte(char))
				continue
			}
			out.WriteString(`\u`)
			for shift := 12; shift >= 0; shift -= 4 {
				out.WriteByte(hexDigits[(char>>shift)&15])
			}
		}
	}
	out.WriteByte('"')
}

func pythonFloat(n float64) string {
	scientific := strconv.FormatFloat(n, 'e', -1, 64)
	_, exponent, _ := strings.Cut(scientific, "e")
	power, err := strconv.Atoi(exponent)
	if err != nil || power < -4 || power >= 16 {
		return scientific
	}
	decimal := strconv.FormatFloat(n, 'f', -1, 64)
	if !strings.Contains(decimal, ".") {
		return decimal + ".0"
	}
	return decimal
}

func formatTime(t time.Time) string {
	if t.Nanosecond() == 0 {
		return t.Format(time.RFC3339)
	}
	return t.Format("2006-01-02T15:04:05.000000Z07:00")
}

// Wire formats Firestore timestamps with Pydantic's microsecond precision.
func Wire(input any) any {
	return formatTimestamps(input, false)
}

// SameSnapshot compares validated models by value, ignoring timezone representations.
func SameSnapshot(a, b Document) bool {
	var x, y strings.Builder
	appendPythonJSON(&x, formatTimestamps(a, true))
	appendPythonJSON(&y, formatTimestamps(b, true))
	return x.String() == y.String()
}

func formatTimestamps(input any, utc bool) any {
	switch value := input.(type) {
	case time.Time:
		if utc {
			value = value.UTC()
		}
		return formatTime(value)
	case Document:
		out := make(Document, len(value))
		for k, v := range value {
			out[k] = formatTimestamps(v, utc)
		}
		return out
	case []any:
		out := make([]any, len(value))
		for i, v := range value {
			out[i] = formatTimestamps(v, utc)
		}
		return out
	default:
		return input
	}
}

// DeviceID binds the install hash to a supported platform.
func DeviceID(platform, hash string) string {
	platform = strings.ToLower(strings.TrimSpace(platform))
	hash = strings.ToLower(strings.TrimSpace(hash))
	switch platform {
	case "android", "ios", "linux", "macos", "web", "windows":
	default:
		return ""
	}
	if len(hash) != 8 || strings.Trim(hash, "0123456789abcdef") != "" {
		return ""
	}
	return platform + "_" + hash
}
