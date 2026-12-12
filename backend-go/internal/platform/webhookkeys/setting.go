package webhookkeys

import (
	"math/big"
	"strings"
	"unicode"
)

// Setting separates delivery from buffering. A cleared endpoint (",5")
// can still request buffering. Callers gate both on the Redis status.
type Setting struct {
	Endpoint string
	seconds  *big.Int
}

// BufferSeconds returns nil for an empty setting or a non-audio webhook.
// Python integers can exceed machine size. Apply buffer limits at the caller.
func (s Setting) BufferSeconds() *big.Int {
	if s.seconds == nil {
		return nil
	}
	return new(big.Int).Set(s.seconds)
}

// ParseSetting mirrors webhook_url_from_setting and get_audio_bytes_webhook_seconds
// on a decoded string (empty for a missing key). JSON has no special meaning.
func ParseSetting(kind Kind, value string) Setting {
	endpoint := value
	var seconds *big.Int
	if kind == AudioBytes && value != "" {
		var suffix string
		endpoint, suffix, _ = strings.Cut(value, ",")
		seconds = interval(suffix)
	}
	// Python str.strip also removes the ASCII information separators.
	return Setting{Endpoint: strings.TrimFunc(endpoint, pythonSpace), seconds: seconds}
}

func pythonSpace(r rune) bool {
	return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f)
}

// int(text) accepts signed decimal digits with single underscores between
// digits. CPython's default conversion limit counts digits only.
func interval(text string) *big.Int {
	text = strings.TrimSpace(text)
	var decimal strings.Builder
	digits := 0
	afterDigit := false
	for i, r := range text {
		switch {
		case i == 0 && (r == '+' || r == '-'):
			decimal.WriteRune(r)
		case afterDigit && r == '_':
			afterDigit = false
		case unicode.IsDigit(r) && digits < 4300:
			// Unicode decimal digits occur in contiguous blocks of ten.
			start := r
			for unicode.IsDigit(start - 1) {
				start--
			}
			decimal.WriteRune('0' + (r-start)%10)
			digits++
			afterDigit = true
		default:
			return big.NewInt(5)
		}
	}
	if afterDigit {
		if n, ok := new(big.Int).SetString(decimal.String(), 10); ok {
			return n
		}
	}
	return big.NewInt(5)
}
