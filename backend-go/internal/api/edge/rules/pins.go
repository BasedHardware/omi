// Package rules holds the edge unit's decisions as pure functions of values. Each function
// states the Python it ports; the vectors under testdata are generated from that Python.
package rules

import (
	"errors"
	"math"
	"sort"
	"strconv"
	"strings"
)

// Pin is one map pin, quantized to four decimals (about 11 m).
type Pin struct {
	Lat float64
	Lng float64
}

const (
	maxPins      = 50
	maxAxisPx    = 640
	cacheVersion = 4
)

// ParsePins parses "lat,lng|lat,lng|..." into bounded, de-duplicated, sorted pins. It
// returns false for every input Python's parse_pins rejects (utils/static_map.py:134-166):
// the route answers all of them with the same 400. Parsing stops at 50 distinct pins, so
// a malformed chunk after the fiftieth is never read.
func ParsePins(raw string) ([]Pin, bool) {
	if raw == "" {
		return nil, false
	}
	var pins []Pin
	seen := map[Pin]struct{}{}
	for chunk := range strings.SplitSeq(raw, "|") {
		parts := strings.Split(chunk, ",")
		if len(parts) != 2 {
			return nil, false
		}
		lat, okLat := parseDecimal(parts[0])
		lng, okLng := parseDecimal(parts[1])
		if !okLat || !okLng {
			return nil, false
		}
		// Written as "inside the range" so that NaN, which compares false, is refused.
		if !(lat >= -90 && lat <= 90) || !(lng >= -180 && lng <= 180) {
			return nil, false
		}
		pin := Pin{Lat: round4(lat), Lng: round4(lng)}
		if _, dup := seen[pin]; dup {
			continue
		}
		seen[pin] = struct{}{}
		pins = append(pins, pin)
		if len(pins) >= maxPins {
			break
		}
	}
	if len(pins) == 0 {
		return nil, false
	}
	sort.SliceStable(pins, func(i, j int) bool {
		if pins[i].Lat != pins[j].Lat {
			return pins[i].Lat < pins[j].Lat
		}
		return pins[i].Lng < pins[j].Lng
	})
	return pins, true
}

// round4 rounds to four decimals the way Python's round(x, 4) does: correctly rounded on
// the exact binary value, ties to even, keeping the sign of zero.
func round4(x float64) float64 {
	v, err := strconv.ParseFloat(strconv.FormatFloat(x, 'f', 4, 64), 64)
	if err != nil {
		return x
	}
	return v
}

// parseDecimal reads one coordinate. The grammar is Python's float() restricted to ASCII
// (departure E4): optional sign, digits with single "_" separators, optional fraction,
// optional exponent, or inf/infinity/nan, with ASCII whitespace trimmed.
func parseDecimal(s string) (float64, bool) {
	s = strings.Trim(s, " \t\n\r\v\f")
	sign := 1.0
	body := s
	if body != "" && (body[0] == '+' || body[0] == '-') {
		if body[0] == '-' {
			sign = -1
		}
		body = body[1:]
	}
	switch strings.ToLower(body) {
	case "inf", "infinity":
		return math.Inf(int(sign)), true
	case "nan":
		return math.NaN(), true
	}
	clean, ok := decimalShape(body)
	if !ok {
		return 0, false
	}
	v, err := strconv.ParseFloat(clean, 64)
	if err != nil && !errors.Is(err, strconv.ErrRange) {
		return 0, false
	}
	return sign * v, true
}

// decimalShape checks an unsigned decimal literal and returns it without underscores.
func decimalShape(s string) (string, bool) {
	whole, rest, ok := digitRun(s)
	if !ok {
		return "", false
	}
	clean := whole
	frac := ""
	if strings.HasPrefix(rest, ".") {
		frac, rest, ok = digitRun(rest[1:])
		if !ok {
			return "", false
		}
		clean += "." + frac
	}
	if whole == "" && frac == "" {
		return "", false
	}
	if rest == "" {
		return clean, true
	}
	if rest[0] != 'e' && rest[0] != 'E' {
		return "", false
	}
	rest = rest[1:]
	expSign := ""
	if rest != "" && (rest[0] == '+' || rest[0] == '-') {
		expSign, rest = rest[:1], rest[1:]
	}
	exp, tail, ok := digitRun(rest)
	if !ok || exp == "" || tail != "" {
		return "", false
	}
	return clean + "e" + expSign + exp, true
}

// digitRun consumes digit ("_"? digit)* from the front of s. It returns the digits with
// underscores removed and the unread remainder; ok is false when an underscore is not
// between two digits.
func digitRun(s string) (digits, rest string, ok bool) {
	var b strings.Builder
	i := 0
	for i < len(s) {
		c := s[i]
		switch {
		case c >= '0' && c <= '9':
			b.WriteByte(c)
		case c == '_':
			prev := i > 0 && s[i-1] >= '0' && s[i-1] <= '9'
			next := i+1 < len(s) && s[i+1] >= '0' && s[i+1] <= '9'
			if !prev || !next {
				return "", "", false
			}
		default:
			return b.String(), s[i:], true
		}
		i++
	}
	return b.String(), "", true
}

// EffectiveDimensions scales an oversized request by one factor so both axes fit the
// provider's 640 px limit and requests that differ only by scale share a cache entry
// (utils/static_map.py:301-310). Callers pass validated sizes (64..1280).
func EffectiveDimensions(width, height int) (int, int) {
	factor := math.Min(1.0, math.Min(maxAxisPx/float64(width), maxAxisPx/float64(height)))
	return int(float64(width) * factor), int(float64(height) * factor)
}

// CacheKeyPayload is the text whose SHA-256 names the cached render. It is byte for byte
// Python's json.dumps({"v": 4, "pins": ..., "w": ..., "h": ..., "theme": ...},
// sort_keys=True) (utils/static_map.py:313-319), so both runtimes share one cache.
func CacheKeyPayload(pins []Pin, width, height int, theme Theme) string {
	var b strings.Builder
	b.WriteString(`{"h": `)
	b.WriteString(strconv.Itoa(height))
	b.WriteString(`, "pins": [`)
	for i, pin := range pins {
		if i > 0 {
			b.WriteString(", ")
		}
		b.WriteString("[" + PyFloatRepr(pin.Lat) + ", " + PyFloatRepr(pin.Lng) + "]")
	}
	b.WriteString(`], "theme": "` + string(theme) + `", "v": ` + strconv.Itoa(cacheVersion))
	b.WriteString(`, "w": ` + strconv.Itoa(width) + "}")
	return b.String()
}

// PyFloatRepr formats a float as Python's repr does: the shortest digits that round-trip,
// fixed notation for exponents in [-4, 16), always with a fractional part.
func PyFloatRepr(v float64) string {
	switch {
	case math.IsNaN(v):
		return "nan"
	case math.IsInf(v, 1):
		return "inf"
	case math.IsInf(v, -1):
		return "-inf"
	}
	sci := strconv.FormatFloat(v, 'e', -1, 64)
	exp, err := strconv.Atoi(sci[strings.IndexByte(sci, 'e')+1:])
	if err != nil || exp < -4 || exp >= 16 {
		return sci
	}
	fixed := strconv.FormatFloat(v, 'f', -1, 64)
	if !strings.Contains(fixed, ".") {
		fixed += ".0"
	}
	return fixed
}
