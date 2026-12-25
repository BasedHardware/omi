package devwebhook

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"unicode/utf16"
)

// clientHiddenFields are the segment keys transcript_segment_for_client drops
// (backend/models/transcript_segment.py), including GROUPING_INTERNAL_FIELDS.
func clientHiddenFields() map[string]bool {
	return map[string]bool{
		"audio_capture_start": true, "audio_capture_end": true, "audio_source": true, "speaker_match_scores": true,
		"provider_speaker": true, "speaker_grouping_shadow": true, "speaker_grouping_shadow_expires_at": true,
		"speaker_grouping_internal": true,
	}
}

var errPayload = errors.New("devwebhook: segment is not a JSON object")

const maxDepth = 64

// transcriptBody is the realtime transcript webhook body exactly as httpx 0.28 encodes
// {'segments': [...], 'session_id': uid}: compact separators, non-ASCII kept (ensure_ascii
// off). With ascii set it is the DLQ copy, which json.dumps encodes ASCII-only.
func transcriptBody(segments []json.RawMessage, uid string, ascii bool) ([]byte, error) {
	var b bytes.Buffer
	b.WriteString(`{"segments":[`)
	hidden := clientHiddenFields()
	for i, segment := range segments {
		if i > 0 {
			b.WriteByte(',')
		}
		dec := json.NewDecoder(bytes.NewReader(segment))
		dec.UseNumber()
		start, err := dec.Token()
		if err != nil || start != json.Delim('{') {
			return nil, errPayload
		}
		if err := encodeObject(&b, dec, ascii, 1, hidden); err != nil {
			return nil, err
		}
	}
	b.WriteString(`],"session_id":`)
	writeString(&b, uid, ascii)
	b.WriteByte('}')
	return b.Bytes(), nil
}

// encodeObject re-encodes an object whose '{' was consumed. Python's json.loads keeps a
// repeated key at its first position with its last value, so this does too. drop names
// keys to leave out at this level only.
func encodeObject(b *bytes.Buffer, dec *json.Decoder, ascii bool, depth int, drop map[string]bool) error {
	if depth > maxDepth {
		return errPayload
	}
	var keys []string
	values := map[string][]byte{}
	for dec.More() {
		token, err := dec.Token()
		if err != nil {
			return errPayload
		}
		key, ok := token.(string)
		if !ok {
			return errPayload
		}
		var value bytes.Buffer
		if err := encodeValue(&value, dec, ascii, depth+1); err != nil {
			return err
		}
		if _, seen := values[key]; !seen {
			keys = append(keys, key)
		}
		values[key] = value.Bytes()
	}
	if end, err := dec.Token(); err != nil || end != json.Delim('}') {
		return errPayload
	}
	b.WriteByte('{')
	first := true
	for _, key := range keys {
		if drop[key] {
			continue
		}
		if !first {
			b.WriteByte(',')
		}
		first = false
		writeString(b, key, ascii)
		b.WriteByte(':')
		b.Write(values[key])
	}
	b.WriteByte('}')
	return nil
}

func encodeValue(b *bytes.Buffer, dec *json.Decoder, ascii bool, depth int) error {
	token, err := dec.Token()
	if err != nil {
		return errPayload
	}
	switch v := token.(type) {
	case json.Delim:
		switch v {
		case '{':
			return encodeObject(b, dec, ascii, depth, nil)
		case '[':
			return encodeArray(b, dec, ascii, depth)
		}
		return errPayload
	case string:
		writeString(b, v, ascii)
	case json.Number:
		// listen encodes numbers with Python's json.dumps, whose literals round-trip.
		b.WriteString(v.String())
	case bool:
		fmt.Fprint(b, v)
	case nil:
		b.WriteString("null")
	default:
		return errPayload
	}
	return nil
}

func encodeArray(b *bytes.Buffer, dec *json.Decoder, ascii bool, depth int) error {
	if depth > maxDepth {
		return errPayload
	}
	b.WriteByte('[')
	for i := 0; dec.More(); i++ {
		if i > 0 {
			b.WriteByte(',')
		}
		if err := encodeValue(b, dec, ascii, depth+1); err != nil {
			return err
		}
	}
	if end, err := dec.Token(); err != nil || end != json.Delim(']') {
		return errPayload
	}
	b.WriteByte(']')
	return nil
}

// writeString matches json.dumps for one string. ensure_ascii=False escapes only quote,
// backslash and control characters; ensure_ascii=True also escapes everything outside
// printable ASCII, as \uXXXX surrogate pairs above the BMP.
func writeString(b *bytes.Buffer, s string, ascii bool) {
	b.WriteByte('"')
	for _, r := range s {
		switch {
		case r == '"':
			b.WriteString(`\"`)
		case r == '\\':
			b.WriteString(`\\`)
		case r == '\n':
			b.WriteString(`\n`)
		case r == '\r':
			b.WriteString(`\r`)
		case r == '\t':
			b.WriteString(`\t`)
		case r == '\b':
			b.WriteString(`\b`)
		case r == '\f':
			b.WriteString(`\f`)
		case r < 0x20:
			fmt.Fprintf(b, `\u%04x`, r)
		case !ascii || r < 0x7f:
			b.WriteRune(r)
		case r > 0xffff:
			hi, lo := utf16.EncodeRune(r)
			fmt.Fprintf(b, `\u%04x\u%04x`, hi, lo)
		default:
			fmt.Fprintf(b, `\u%04x`, r)
		}
	}
	b.WriteByte('"')
}

// truncateRunes is Python's s[:n] on a str.
func truncateRunes(s string, n int) string {
	i := 0
	for pos := range s {
		if i == n {
			return s[:pos]
		}
		i++
	}
	return s
}

// pyStr is a JSON string literal for the DLQ entry (ASCII-only).
func pyStr(s string) string {
	var b bytes.Buffer
	writeString(&b, s, true)
	return b.String()
}
