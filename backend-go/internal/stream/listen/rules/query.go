// Package rules holds the listen edge's decisions as pure functions: which sessions use the
// edge, when a batch is flushed, how a session ends, and what a client text message is. It
// reads no clock and does no I/O: the session passes in the facts and performs the result.
package rules

import (
	"strconv"
	"strings"
	"unicode/utf8"
)

// Python's /v4/listen defaults (backend/routers/transcribe.py:listen_handler).
const (
	DefaultCodec      = "pcm8"
	DefaultSampleRate = 8000
	DefaultChannels   = 1
	DefaultLanguage   = "en"
)

// VADGate is the client's vad_gate override. Python honours only the two named values.
type VADGate uint8

// The vad_gate values.
const (
	// VADGateDefault is absent or any other value; Python decides.
	VADGateDefault VADGate = iota
	// VADGateEnabled is vad_gate=enabled.
	VADGateEnabled
	// VADGateDisabled is vad_gate=disabled.
	VADGateDisabled
)

// Role is the conversation role. Python honours "meeting"; anything else is ambient.
type Role uint8

// The conversation roles.
const (
	// RoleAmbient is the default role.
	RoleAmbient Role = iota
	// RoleMeeting is conversation_role=meeting.
	RoleMeeting
)

// Query is what the edge reads from the client's query string. Raw is forwarded to Python
// untouched, so an absent key stays absent there; the other fields are Python's view of it.
type Query struct {
	Raw              string
	Codec            string
	SampleRate       int
	Channels         int
	Language         string
	CustomSTT        bool
	VADGate          VADGate
	LocalPreview     bool
	ConversationRole Role
	// badRate and badChannels are true while the key's last value is not a plain decimal.
	badRate, badChannels bool
}

// Unparsed is true when sample_rate or channels is not a plain decimal integer. Python may
// still accept such a value, so the edge leaves the session to Python.
func (q *Query) Unparsed() bool { return q.badRate || q.badChannels }

// ParseQuery reads a raw query string the way Starlette and FastAPI do: split on "&", a
// piece without "=" is a key with an empty value, "+" is a space, percent escapes decode as
// UTF-8 with invalid bytes replaced, and the last value of a repeated key wins. Absent keys
// take Python's defaults.
func ParseQuery(raw string) Query {
	q := Query{
		Raw: raw, Codec: DefaultCodec, SampleRate: DefaultSampleRate, Channels: DefaultChannels,
		Language: DefaultLanguage,
	}
	for piece := range strings.SplitSeq(raw, "&") {
		if piece == "" {
			continue
		}
		key, value, _ := strings.Cut(piece, "=")
		q.set(unquote(key), unquote(value))
	}
	return q
}

func (q *Query) set(key, value string) {
	switch key {
	case "codec":
		q.Codec = value
	case "sample_rate":
		q.SampleRate, q.badRate = integer(value)
	case "channels":
		q.Channels, q.badChannels = integer(value)
	case "language":
		q.Language = value
	case "custom_stt":
		q.CustomSTT = value == "enabled"
	case "vad_gate":
		switch value {
		case "enabled":
			q.VADGate = VADGateEnabled
		case "disabled":
			q.VADGate = VADGateDisabled
		default:
			q.VADGate = VADGateDefault
		}
	case "local_preview":
		q.LocalPreview = value == "enabled"
	case "conversation_role":
		q.ConversationRole = RoleAmbient
		if value == "meeting" {
			q.ConversationRole = RoleMeeting
		}
	}
}

// integer accepts only a canonical decimal: digits, no sign, no leading zero, at most nine.
// It reports bad for anything else. A repeated key is judged by its last value, as in Python.
func integer(value string) (n int, bad bool) {
	n, err := strconv.Atoi(value)
	if err != nil || len(value) > 9 || n < 0 || strconv.Itoa(n) != value {
		return 0, true
	}
	return n, false
}

// unquote is Python's urllib.parse.unquote_plus with errors="replace".
func unquote(s string) string {
	if !strings.ContainsAny(s, "+%") {
		return s
	}
	out := make([]byte, 0, len(s))
	for i := 0; i < len(s); i++ {
		switch {
		case s[i] == '+':
			out = append(out, ' ')
		case s[i] == '%' && i+2 < len(s) && isHex(s[i+1]) && isHex(s[i+2]):
			out = append(out, unhex(s[i+1])<<4|unhex(s[i+2]))
			i += 2
		default:
			out = append(out, s[i])
		}
	}
	if !utf8.Valid(out) {
		// Python replaces each maximal ill-formed subsequence separately.
		// A truncated prefix consumes its continuation bytes, while an
		// invalid next byte starts a new sequence.
		var decoded strings.Builder
		for len(out) > 0 {
			r, n := utf8.DecodeRune(out)
			if r == utf8.RuneError && n == 1 {
				for n < len(out) && !utf8.FullRune(out[:n+1]) {
					n++
				}
			}
			decoded.WriteRune(r)
			out = out[n:]
		}
		return decoded.String()
	}
	return string(out)
}

func isHex(c byte) bool {
	return '0' <= c && c <= '9' || 'a' <= c && c <= 'f' || 'A' <= c && c <= 'F'
}

func unhex(c byte) byte {
	switch {
	case c >= 'a':
		return c - 'a' + 10
	case c >= 'A':
		return c - 'A' + 10
	default:
		return c - '0'
	}
}
