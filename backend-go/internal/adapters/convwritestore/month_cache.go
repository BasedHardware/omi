package convwritestore

import (
	"context"
	"encoding/json"
	"fmt"
	"math/big"
	"strings"
	"time"
	"unicode/utf16"
)

// SetUsagePlane scopes Python's fsr_read_cache keys to the Firestore database.
func (s *Polls) SetUsagePlane(project, database string) {
	if database == "" {
		database = "(default)"
	}
	s.usage.plane = cachePair(project, database)
}

// fsr_read_cache._root and plane_id use compact JSON with ensure_ascii.
func cachePair(a, b string) string {
	var raw, ascii strings.Builder
	enc := json.NewEncoder(&raw)
	enc.SetEscapeHTML(false)
	if err := enc.Encode([]string{a, b}); err != nil {
		return ""
	}
	for _, ch := range strings.TrimSuffix(raw.String(), "\n") {
		switch {
		case ch < 127:
			ascii.WriteRune(ch)
		case ch <= 0xffff:
			fmt.Fprintf(&ascii, `\u%04x`, ch)
		default:
			hi, lo := utf16.EncodeRune(ch)
			fmt.Fprintf(&ascii, `\u%04x\u%04x`, hi, lo)
		}
	}
	return ascii.String()
}

// Read the writer fence, generation and data atomically. Never initialize
// a generation or publish into Python's shared cache from a read snapshot.
const readUsage = `
if redis.call('SCARD', KEYS[2]) > 0 then return {} end
local generation = redis.call('GET', KEYS[1])
if not generation then return {} end
return {generation, redis.call('GET', KEYS[3]) or ''}
`

func (s *Polls) cachedSeconds(ctx context.Context, uid string, month, cutoff time.Time) (*big.Int, bool) {
	if s.Redis == nil || s.usage.plane == "" {
		return nil, false
	}
	root := "fsr:s4:v2:" + cachePair("usage_month_cache", uid)
	variant := "all"
	if !cutoff.IsZero() {
		variant = "since:" + cutoff.Format(time.DateOnly)
	}
	key := root + ":data:" + s.usage.plane + ":" + month.Format("2006-01") + ":" + variant
	ctx, cancel := context.WithTimeout(ctx, 100*time.Millisecond)
	defer cancel()
	state, err := s.Redis.Do(ctx, "EVAL", readUsage, "3", root+":generation", root+":writers", key)
	if err != nil || len(state.Items) != 2 {
		return nil, false
	}
	return cachedPayload(state.Items[0].Str, state.Items[1].Str)
}

// _s4_valid_month_stats rejects partial payloads. A valid cache hit with
// fractional (including 10.0) seconds reaches Python's usage_invalid path.
func cachedPayload(generation, raw string) (*big.Int, bool) {
	var envelope row
	decoder := json.NewDecoder(strings.NewReader(raw))
	decoder.UseNumber()
	if generation == "" || !json.Valid([]byte(raw)) || decoder.Decode(&envelope) != nil || envelope["generation"] != generation {
		return nil, false
	}
	payload := obj(envelope["payload"])
	if v, ok := payload["go_published_seconds"]; ok && v == nil {
		return nil, false
	}
	var seconds *big.Int
	for _, key := range usageFields() {
		n, ok := payload[key].(json.Number)
		if !ok {
			return nil, false
		}
		value, err := n.Float64()
		if err != nil || value < 0 {
			return nil, false
		}
		if key == "transcription_seconds" {
			seconds, _ = new(big.Int).SetString(n.String(), 10)
		}
	}
	return seconds, true
}
