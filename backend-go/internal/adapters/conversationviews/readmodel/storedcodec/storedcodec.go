// Package storedcodec decodes a conversation's stored transcript and its JSON sidecars as the
// Python read path does (SCA-9191, component C1).
//
// Python is the specification:
//   - Transcript follows database/conversations.py:prepare_conversation_for_read and
//     _decrypt_conversation_data, and database/transcript_pointer.py:decode_stored_transcript.
//   - RevealJSON follows database/conversations.py:_reveal_json_value. Each caller swallows its
//     error differently; that rule stays with the caller (rowprep).
//
// Nothing here logs, and no error carries key material, ciphertext or plaintext.
package storedcodec

import (
	"bytes"
	"compress/zlib"
	"encoding/json"
	"errors"
	"io"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// ErrUndecodable is every failure of RevealJSON. Python raises a ValueError family error in
// each of these cases; the message is fixed so it can be logged.
var ErrUndecodable = errors.New("storedcodec: undecodable stored value")

// ErrUnprovable means Python's result for this value cannot be reproduced exactly: Python may
// decode it, or raise, where Go would decode it differently. A caller must not serve it and must
// not swallow it as a decode failure; the request answers unavailable.
var ErrUnprovable = readmodel.ErrUnprovable

// The forms and outcomes of readmodel.Transcript.
const (
	formAbsent     readmodel.TranscriptForm = "absent"
	formInline     readmodel.TranscriptForm = "inline"
	formCompressed readmodel.TranscriptForm = "compressed"
	formEncrypted  readmodel.TranscriptForm = "encrypted"
	formMultipart  readmodel.TranscriptForm = "multipart"
	formLake       readmodel.TranscriptForm = "lake"

	outcomeOK          readmodel.TranscriptOutcome = "ok"
	outcomeEmpty       readmodel.TranscriptOutcome = "empty"
	outcomeDropped     readmodel.TranscriptOutcome = "dropped"
	outcomeUnavailable readmodel.TranscriptOutcome = "unavailable"
	outcomeUnprovable  readmodel.TranscriptOutcome = "unprovable"
)

// Transcript decodes f["transcript_segments"] for owner as prepare_conversation_for_read does.
//
// pointer loads a multipart transcript's stored parts (transcript_multipart.load_parts): given
// the manifest it returns each part's stored "blob" ([]byte or string) in manifest "parts"
// order, nil for a part that does not exist. Any error from it answers "unavailable", as every
// multipart failure raises in Python.
//
// Outcomes:
//   - "ok": Segments is the decoded list.
//   - "empty": Python swallowed a decode failure and wrote [] (enhanced rows, malformed or
//     foreign object-lake pointers).
//   - "dropped": a standard compressed blob failed; Python pops transcript_segments and
//     transcript_segments_compressed.
//   - "unprovable": Python may decode the stored value where Go cannot reproduce it exactly
//     (ErrUnprovable); the caller refuses the row with a counted reason, never a 500.
//   - "unavailable": Python raises (multipart failure, a well-formed lake pointer with the
//     prod lake bucket unset), or keeps a value that is not a list, which its response model
//     then rejects.
func Transcript(c crypt.Codec, owner string, f map[string]any, pointer func(map[string]any) ([]any, error)) readmodel.Transcript {
	raw, present := f["transcript_segments"]
	if !present {
		return readmodel.Transcript{Form: formAbsent, Outcome: outcomeOK}
	}
	if manifest, ok := raw.(map[string]any); ok {
		return pointerTranscript(c, owner, manifest, pointer)
	}
	compressed := truthy(f["transcript_segments_compressed"])
	if f["data_protection_level"] == "enhanced" {
		return enhanced(c, owner, raw, compressed)
	}
	return standard(raw, compressed)
}

// enhanced is _decrypt_conversation_data: a failure to decode becomes [].
func enhanced(c crypt.Codec, owner string, raw any, compressed bool) readmodel.Transcript {
	var form readmodel.TranscriptForm
	var parsed any
	var err error
	switch v := raw.(type) {
	case []any:
		return readmodel.Transcript{Form: formInline, Outcome: outcomeOK, Segments: deepCopyList(v)}
	case string:
		form = formEncrypted
		parsed, err = revealString(c, owner, v, compressed)
	case []byte:
		form = formCompressed
		if !compressed {
			return readmodel.Transcript{Form: form, Outcome: outcomeUnavailable, NonList: raw}
		}
		parsed, err = zlibJSON(v)
	default:
		return readmodel.Transcript{Form: formInline, Outcome: outcomeUnavailable, NonList: raw}
	}
	if errors.Is(err, ErrUnprovable) {
		return readmodel.Transcript{Form: form, Outcome: outcomeUnprovable}
	}
	if err != nil {
		return readmodel.Transcript{Form: form, Outcome: outcomeEmpty, Segments: []any{}}
	}
	list, ok := parsed.([]any)
	if !ok {
		return readmodel.Transcript{Form: form, Outcome: outcomeUnavailable, NonList: parsed}
	}
	return readmodel.Transcript{Form: form, Outcome: outcomeOK, Segments: list}
}

// standard is the standard-level branch of prepare_conversation_for_read.
func standard(raw any, compressed bool) readmodel.Transcript {
	switch v := raw.(type) {
	case []any:
		return readmodel.Transcript{Form: formInline, Outcome: outcomeOK, Segments: deepCopyList(v)}
	case []byte:
		if !compressed {
			return readmodel.Transcript{Form: formCompressed, Outcome: outcomeUnavailable, NonList: raw}
		}
		parsed, err := zlibJSON(v)
		if errors.Is(err, ErrUnprovable) {
			return readmodel.Transcript{Form: formCompressed, Outcome: outcomeUnprovable}
		}
		list, ok := parsed.([]any)
		if err != nil || !ok || !allMaps(list) {
			return readmodel.Transcript{Form: formCompressed, Outcome: outcomeDropped}
		}
		return readmodel.Transcript{Form: formCompressed, Outcome: outcomeOK, Segments: list}
	case string:
		return readmodel.Transcript{Form: formEncrypted, Outcome: outcomeUnavailable, NonList: raw}
	}
	return readmodel.Transcript{Form: formInline, Outcome: outcomeUnavailable, NonList: raw}
}

// BlobAbsent reports whether Python's read path would answer None for this row because its
// transcript blob is gone (transcript_pointer.TranscriptBlobAbsent, outcome "row_absent"). Only
// an object-lake pointer can raise that, and only after fetching the object; with the prod lake
// bucket unset (BUCKET_OBJECT_LAKE="") Python raises before any fetch, so no row is
// blob-absent. A multipart part that is missing raises instead (Transcript answers
// "unavailable"). The detail route calls this before its lock and bridge checks.
func BlobAbsent(readmodel.Stored) bool {
	return false
}

// RevealJSON is _reveal_json_value: a dict or list is returned as is; a string is decrypted
// (falling back to itself, as encryption.decrypt does) and parsed, from lowercase-or-uppercase
// hex of zlib when compressed; bytes are parsed from zlib when compressed. Anything else, and
// every decode failure, is ErrUndecodable. A value Go cannot decode exactly as Python does is
// ErrUnprovable, which no caller may swallow.
func RevealJSON(c crypt.Codec, owner string, raw any, compressed bool) (any, error) {
	switch v := raw.(type) {
	case map[string]any, []any:
		return v, nil
	case string:
		return revealString(c, owner, v, compressed)
	case []byte:
		if compressed {
			return zlibJSON(v)
		}
	}
	return nil, ErrUndecodable
}

// revealString decrypts a stored string and parses it, from hex of zlib when compressed.
func revealString(c crypt.Codec, owner, raw string, compressed bool) (any, error) {
	payload, err := decrypt(c, owner, raw)
	if err != nil {
		return nil, err
	}
	if compressed {
		return hexZlibJSON(payload)
	}
	return loadJSON([]byte(payload))
}

func hexZlibJSON(payload string) (any, error) {
	data, err := fromHex(payload)
	if err != nil {
		return nil, err
	}
	return zlibJSON(data)
}

// fromHex is Python's bytes.fromhex: pairs of hex digits, either case, with ASCII whitespace
// allowed between pairs only.
func fromHex(s string) ([]byte, error) {
	out := make([]byte, 0, len(s)/2)
	for i := 0; i < len(s); {
		if strings.IndexByte(" \t\n\r\v\f", s[i]) >= 0 {
			i++
			continue
		}
		if i+1 >= len(s) {
			return nil, ErrUndecodable
		}
		hi, ok1 := hexDigit(s[i])
		lo, ok2 := hexDigit(s[i+1])
		if !ok1 || !ok2 {
			return nil, ErrUndecodable
		}
		out = append(out, hi<<4|lo)
		i += 2
	}
	return out, nil
}

func hexDigit(b byte) (byte, bool) {
	switch {
	case '0' <= b && b <= '9':
		return b - '0', true
	case 'a' <= b && b <= 'f':
		return b - 'a' + 10, true
	case 'A' <= b && b <= 'F':
		return b - 'A' + 10, true
	}
	return 0, false
}

// zlibJSON is json.loads(zlib.decompress(data).decode('utf-8')). zlib.decompress ignores
// bytes after the end of the stream, and so does this.
func zlibJSON(data []byte) (any, error) {
	z, err := zlib.NewReader(bytes.NewReader(data))
	if err != nil {
		return nil, ErrUndecodable
	}
	plain, err := io.ReadAll(z)
	if err != nil {
		return nil, ErrUndecodable
	}
	return loadJSON(plain)
}

// loadJSON is json.loads on UTF-8 text: integers become int64, other numbers float64. Where
// Python's result differs from what Go can hold or decode, it is ErrUnprovable (see exact.go).
func loadJSON(data []byte) (any, error) {
	if !utf8.Valid(data) {
		return nil, ErrUndecodable
	}
	if tooDeep(data) {
		return nil, ErrUnprovable
	}
	v, err := decodeJSON(data)
	if err != nil {
		if pythonOnlyJSON(data) {
			return nil, ErrUnprovable
		}
		return nil, ErrUndecodable
	}
	if loneSurrogate(data) {
		return nil, ErrUnprovable
	}
	return numbers(v)
}

func decodeJSON(data []byte) (any, error) {
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.UseNumber()
	var v any
	if err := dec.Decode(&v); err != nil {
		return nil, err
	}
	if len(bytes.Trim(data[dec.InputOffset():], " \t\n\r")) != 0 {
		return nil, ErrUndecodable
	}
	return v, nil
}

// numbers turns json.Number into int64 or float64. An integer beyond int64 is a Python int Go
// cannot hold, so it is ErrUnprovable.
func numbers(v any) (any, error) {
	var err error
	switch x := v.(type) {
	case map[string]any:
		for k, item := range x {
			if x[k], err = numbers(item); err != nil {
				return nil, err
			}
		}
	case []any:
		for i, item := range x {
			if x[i], err = numbers(item); err != nil {
				return nil, err
			}
		}
	case json.Number:
		s := x.String()
		if !strings.ContainsAny(s, ".eE") {
			n, err := strconv.ParseInt(s, 10, 64)
			if err != nil {
				return nil, ErrUnprovable
			}
			return n, nil
		}
		// Python's float() turns an out-of-range literal into ±inf. ParseFloat returns the
		// same ±inf with ErrRange; a JSON number literal fails it in no other way.
		f, err := strconv.ParseFloat(s, 64)
		if err != nil && !errors.Is(err, strconv.ErrRange) {
			return nil, ErrUndecodable
		}
		return f, nil
	}
	return v, nil
}

func allMaps(list []any) bool {
	for _, item := range list {
		if _, ok := item.(map[string]any); !ok {
			return false
		}
	}
	return true
}

// truthy is Python's bool() over a stored value.
func truthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case int64:
		return x != 0
	case float64:
		return x != 0
	case string:
		return x != ""
	case []byte:
		return len(x) > 0
	case []any:
		return len(x) > 0
	case map[string]any:
		return len(x) > 0
	}
	return true
}

// deepCopyList matches prepare_conversation_for_read's deepcopy of the stored document, so a
// later step that edits a segment never edits the stored fields.
func deepCopyList(list []any) []any {
	out := make([]any, len(list))
	for i, item := range list {
		out[i] = deepCopy(item)
	}
	return out
}

func deepCopy(v any) any {
	switch x := v.(type) {
	case map[string]any:
		out := make(map[string]any, len(x))
		for k, item := range x {
			out[k] = deepCopy(item)
		}
		return out
	case []any:
		return deepCopyList(x)
	case []byte:
		return append([]byte(nil), x...)
	}
	return v
}
