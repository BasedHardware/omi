package userstailstore

import (
	"bytes"
	"encoding/json"
	"fmt"
	"math"
	"strconv"
	"strings"
	"unicode/utf16"

	"github.com/google/uuid"
)

// The projection's capture alias uses uuid5 over Python json.dumps, including
// spaces, surrogate escapes and a decimal point on integral timestamps.
func captureAlias(d doc) (string, error) {
	raw, present := d["capture_at"]
	if !present || !populated(d["projection_binding"]) {
		return "", nil
	}
	b := field[doc](d, "projection_binding")
	uid, ok := b["owner_id"].(string)
	if !ok {
		return "", errUnsupported
	}
	source := "omi"
	if v, exists := b["source"]; exists {
		source, ok = v.(string)
		if !ok {
			return "", errUnsupported
		}
	}
	device := "null"
	if b["client_device_id"] != nil {
		v, valid := b["client_device_id"].(string)
		if !valid {
			return "", errUnsupported
		}
		device = captureString(v)
	}
	stamp, err := captureTime(raw)
	if err != nil {
		return "", err
	}
	parts := []string{captureString(uid), captureString(source), device, strconv.FormatBool(populated(b["is_locked"])), stamp}
	return uuid.NewSHA1(uuid.NameSpaceURL, []byte("["+strings.Join(parts, ", ")+"]")).String(), nil
}

func captureTime(raw any) (string, error) {
	var n float64
	switch x := raw.(type) {
	case int64:
		n = float64(x)
	case float64:
		n = x
	case string:
		var err error
		n, err = strconv.ParseFloat(strings.TrimSpace(x), 64)
		if err != nil {
			return "", err
		}
	default:
		return "", errUnsupported
	}
	if math.IsNaN(n) || math.IsInf(n, 0) {
		return "", errUnsupported
	}
	if mag := math.Abs(n); mag != 0 && (mag < 1e-4 || mag >= 1e16) {
		return strconv.FormatFloat(n, 'e', -1, 64), nil
	}
	s := strconv.FormatFloat(n, 'f', -1, 64)
	if !strings.Contains(s, ".") {
		s += ".0"
	}
	return s, nil
}

func captureString(s string) string {
	var encoded bytes.Buffer
	enc := json.NewEncoder(&encoded)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(s); err != nil {
		return ""
	}
	var out strings.Builder
	for _, c := range utf16.Encode([]rune(strings.TrimSuffix(encoded.String(), "\n"))) {
		if c < 127 {
			out.WriteByte(byte(c))
		} else {
			fmt.Fprintf(&out, "\\u%04x", c)
		}
	}
	return out.String()
}
