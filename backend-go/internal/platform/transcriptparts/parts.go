// Package transcriptparts reads and writes the multipart transcript format of Python's
// database/transcript_multipart.py (omi_transcript_parts_v1 with the owner_encrypted_binary_v2
// body codec) and plans part retirement as database/transcript_part_retirement.py does.
//
// A parent document's transcript_segments holds a manifest. Each part is an immutable child
// document users/{uid}/conversations/{cid}/transcript_parts/{sha256(blob)} with one field,
// blob. The last part, the tail, is stored in the manifest itself. Every part and the tail
// are AES-GCM over zlib-compressed JSON under the owner's key, bound to the format, codec,
// owner and conversation.
package transcriptparts

import (
	"bytes"
	"compress/zlib"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"regexp"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// The stored names and limits, as transcript_multipart.py and transcript_part_retirement.py.
const (
	Format     = "omi_transcript_parts_v1"
	BodyCodec  = "owner_encrypted_binary_v2"
	Collection = "transcript_parts"
	// MarkerID is the retirement marker's document ID in Collection.
	MarkerID = "_retirement"
	// PresentField marks a parent that has, or once had, child parts.
	PresentField = "transcript_parts_present"
	// TrackedField fingerprints the parent's live part IDs.
	TrackedField = "transcript_part_retirement_tracked"

	maxParts             = 128
	maxPartBytes         = 384 << 10
	maxDecodedPart       = 2 << 20
	maxDecodedTranscript = 16 << 20
	minEncryptedBody     = 12 + 16 + 1
)

// ErrInvalid is a manifest, part or plan that cannot be verified or written. It carries no
// detail, because a manifest belongs to a user.
var ErrInvalid = errors.New("transcriptparts: invalid multipart transcript")

var digestPattern = regexp.MustCompile(`^[0-9a-f]{64}$`)

// Is reports whether a stored transcript_segments value is a multipart manifest.
func Is(value any) bool {
	m, ok := value.(map[string]any)
	return ok && m["format"] == Format
}

// Manifest is a parsed manifest written with the encrypted body codec.
type Manifest struct {
	cid          string
	parts        []string
	tail         []byte
	sizes        []int64
	fingerprints []string
	starts       []float64
	tailPrint    string
	// opened holds each part Load opened, tail last, exactly as stored.
	opened [][]any
}

func copySegments(part []any) []any {
	out := make([]any, len(part))
	for i, item := range part {
		out[i] = deepCopy(item)
	}
	return out
}

// deepCopy copies decoded JSON.
func deepCopy(value any) any {
	switch v := value.(type) {
	case map[string]any:
		out := make(map[string]any, len(v))
		for key, item := range v {
			out[key] = deepCopy(item)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = deepCopy(item)
		}
		return out
	}
	return value
}

// Parse checks a manifest as Manifest.parse does, for conversation cid. Only the encrypted
// body codec is accepted: an older manifest is refused, never rewritten.
func Parse(cid string, value any) (Manifest, error) {
	m, ok := value.(map[string]any)
	if !ok || m["format"] != Format || m["conversation_id"] != cid || m["body_codec"] != BodyCodec {
		return Manifest{}, ErrInvalid
	}
	parts, ok := stringList(m["parts"])
	if !ok || len(parts) == 0 || len(parts) > maxParts || len(compactSet(parts)) != len(parts) ||
		slices.ContainsFunc(parts, func(p string) bool { return !digestPattern.MatchString(p) }) {
		return Manifest{}, ErrInvalid
	}
	sizes, ok := m["decoded_sizes"].([]any)
	if !ok || len(sizes) != len(parts)+1 {
		return Manifest{}, ErrInvalid
	}
	out := Manifest{cid: cid, parts: parts, sizes: make([]int64, len(sizes))}
	for i, raw := range sizes {
		size, isInt := raw.(int64)
		if !isInt || size < 1 || size > maxDecodedPart {
			return Manifest{}, ErrInvalid
		}
		out.sizes[i] = size
	}
	out.tail, ok = m["tail"].([]byte)
	if !ok || len(out.tail) < minEncryptedBody || len(out.tail) > maxPartBytes {
		return Manifest{}, ErrInvalid
	}
	// Fingerprints and starts only let a later write keep unchanged parts. Without valid
	// ones every part is written again.
	if prints, valid := stringList(m["fingerprints"]); valid && len(prints) == len(parts) {
		out.fingerprints = prints
		if tail, isString := m["tail_fingerprint"].(string); isString {
			out.tailPrint = tail
		}
	}
	if starts, valid := floats(m["starts"]); valid && len(starts) == len(parts)+1 && slices.IsSorted(starts) {
		out.starts = starts
	}
	return out, nil
}

// Parts returns the live part IDs in order.
func (m *Manifest) Parts() []string { return slices.Clone(m.parts) }

// Decode opens every part and then the tail into one segment list. blobs holds each part's
// stored bytes by ID; a blob must match its ID. Numbers are json.Number, as the inline
// transcript decoder returns them.
func (m *Manifest) Decode(codec crypt.Codec, owner string, blobs map[string][]byte) ([]any, error) {
	return m.Load(codec, owner, blobs)
}

// Load is Decode that also keeps each opened part, tail last, so Prepare can match an
// unchanged part by its stored content as well as its stored fingerprint.
func (m *Manifest) Load(codec crypt.Codec, owner string, blobs map[string][]byte) ([]any, error) {
	aad := AAD(owner, m.cid)
	var segments []any
	m.opened = nil
	remaining := int64(maxDecodedTranscript)
	for i, key := range append(slices.Clone(m.parts), "") {
		blob := m.tail
		if key != "" {
			blob = blobs[key]
			if len(blob) > maxPartBytes || ID(blob) != key {
				return nil, ErrInvalid
			}
		}
		part, used, err := openPart(codec, owner, aad, blob, min(remaining, m.sizes[i]))
		if err != nil {
			return nil, err
		}
		remaining -= used
		// The caller may change what it gets back: keep a copy that is the stored content.
		m.opened = append(m.opened, part)
		segments = append(segments, copySegments(part)...)
	}
	return segments, nil
}

func openPart(codec crypt.Codec, owner string, aad, blob []byte, limit int64) ([]any, int64, error) {
	if len(blob) < minEncryptedBody {
		return nil, 0, ErrInvalid
	}
	compressed, err := codec.OpenBinaryAAD(owner, blob, aad)
	if err != nil {
		return nil, 0, ErrInvalid
	}
	src := bytes.NewReader(compressed)
	reader, err := zlib.NewReader(src)
	if err != nil {
		return nil, 0, ErrInvalid
	}
	plain, err := io.ReadAll(io.LimitReader(reader, limit+1))
	if closeErr := reader.Close(); err != nil || closeErr != nil || int64(len(plain)) > limit || src.Len() != 0 {
		return nil, 0, ErrInvalid
	}
	dec := json.NewDecoder(bytes.NewReader(plain))
	dec.UseNumber()
	var segments []any
	if !json.Valid(plain) || dec.Decode(&segments) != nil || segments == nil {
		return nil, 0, ErrInvalid
	}
	for _, segment := range segments {
		if _, ok := segment.(map[string]any); !ok {
			return nil, 0, ErrInvalid
		}
	}
	return segments, int64(len(plain)), nil
}

// ID is a part's content address.
func ID(blob []byte) string {
	sum := sha256.Sum256(blob)
	return hex.EncodeToString(sum[:])
}

// AAD is transcript_multipart._body_aad: json.dumps([format, codec, uid, cid],
// separators=(',', ':')) with Python's default ASCII escaping.
func AAD(owner, cid string) []byte {
	var b strings.Builder
	b.WriteByte('[')
	for i, s := range []string{Format, BodyCodec, owner, cid} {
		if i > 0 {
			b.WriteByte(',')
		}
		pyJSONString(&b, s)
	}
	b.WriteByte(']')
	return []byte(b.String())
}

// pyJSONString writes s as Python's json.dumps(ensure_ascii=True) does: everything outside
// printable ASCII is escaped, astral characters as a surrogate pair.
func pyJSONString(b *strings.Builder, s string) {
	b.WriteByte('"')
	for _, r := range s {
		switch {
		case r == '"' || r == '\\':
			b.WriteByte('\\')
			b.WriteRune(r)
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
		case r >= 0x20 && r < 0x7f:
			b.WriteRune(r)
		case r > 0xffff:
			r -= 0x10000
			fmt.Fprintf(b, `\u%04x\u%04x`, 0xd800+(r>>10), 0xdc00+(r&0x3ff))
		default:
			fmt.Fprintf(b, `\u%04x`, r)
		}
	}
	b.WriteByte('"')
}

// Tracked is live_fingerprint: the codec and a digest of the sorted live IDs.
func Tracked(ids []string) string {
	sorted := slices.Sorted(slices.Values(ids))
	sum := sha256.Sum256([]byte(strings.Join(sorted, "")))
	return BodyCodec + ":" + hex.EncodeToString(sum[:])
}

// LiveIDs is live_ids for a stored transcript value: a manifest's parts, nothing for an
// inline value, and an error for any other map, whose children cannot be proven unreferenced.
func LiveIDs(cid string, value any) ([]string, error) {
	if _, isMap := value.(map[string]any); !isMap {
		return nil, nil
	}
	m, err := Parse(cid, value)
	if err != nil {
		return nil, err
	}
	return m.Parts(), nil
}

func compactSet(values []string) map[string]bool {
	set := make(map[string]bool, len(values))
	for _, v := range values {
		set[v] = true
	}
	return set
}

func stringList(value any) ([]string, bool) {
	raw, ok := value.([]any)
	if !ok {
		return nil, false
	}
	out := make([]string, len(raw))
	for i, item := range raw {
		if out[i], ok = item.(string); !ok {
			return nil, false
		}
	}
	return out, true
}

func floats(value any) ([]float64, bool) {
	raw, ok := value.([]any)
	if !ok {
		return nil, false
	}
	out := make([]float64, len(raw))
	for i, item := range raw {
		number, valid := Number(item)
		if !valid {
			return nil, false
		}
		out[i] = number
	}
	return out, true
}
