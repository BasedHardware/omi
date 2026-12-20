package storedcodec

import (
	"bytes"
	"compress/zlib"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"math"
	"regexp"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// Pointers: transcript_pointer.decode_stored_transcript on a dict.

const (
	multipartFormat     = "omi_transcript_parts_v1"
	encryptedBodyCodec  = "owner_encrypted_binary_v2"
	minEncryptedBody    = 12 + 16 + 1
	maxParts            = 128
	maxPartBytes        = 384 * 1024
	maxAtomicBytes      = 896 * 1024
	maxDecodedPartBytes = 2 * 1024 * 1024
	maxDecodedBytes     = 16 * 1024 * 1024
	lakeMinBytes        = 21 + 16 // object_lake._HEADER.size + 16
	lakeMaxBytes        = 32*1024*1024 + 65536
)

var digestPattern = regexp.MustCompile(`^[0-9a-f]{64}$`)

func pointerTranscript(c crypt.Codec, owner string, m map[string]any, pointer func(map[string]any) ([]any, error)) readmodel.Transcript {
	if m["format"] == multipartFormat {
		segments, ends, ok, unprovable := multipart(c, owner, m, pointer)
		if unprovable {
			return readmodel.Transcript{Form: formMultipart, Outcome: outcomeUnprovable}
		}
		if !ok {
			return readmodel.Transcript{Form: formMultipart, Outcome: outcomeUnavailable}
		}
		return readmodel.Transcript{Form: formMultipart, Outcome: outcomeOK, Segments: segments, PartEnds: ends}
	}
	// object_lake.LakeObjectRef.from_pointer_dict and transcript_pointer._ref. A malformed or
	// foreign pointer is LakeObjectCorrupt, which the read path turns into []. A valid one
	// raises, because the prod lake bucket (BUCKET_OBJECT_LAKE) is unset.
	if !validLakePointer(owner, m) {
		return readmodel.Transcript{Form: formLake, Outcome: outcomeEmpty, Segments: []any{}}
	}
	return readmodel.Transcript{Form: formLake, Outcome: outcomeUnavailable}
}

func validLakePointer(owner string, m map[string]any) bool {
	for _, k := range []string{"bucket", "key", "sha256", "bytes", "class", "dek_version"} {
		if _, ok := m[k]; !ok {
			return false
		}
	}
	key, ok := m["key"].(string)
	if !ok {
		return false
	}
	parts := strings.Split(key, "/")
	if len(parts) != 6 {
		return false
	}
	release, spaces, sid, class, entity, digest := parts[0], parts[1], parts[2], parts[3], parts[4], parts[5]
	bucket, bucketOK := m["bucket"].(string)
	size, sizeOK := m["bytes"].(int64)
	dek, dekOK := m["dek_version"].(int64)
	return lakeSegment(release) && lakeSegment(sid) && lakeSegment(entity) && class == "transcript" &&
		bucketOK && lakeSegment(bucket) && spaces == "spaces" && digestPattern.MatchString(digest) &&
		m["sha256"] == digest && m["class"] == class &&
		sizeOK && size >= lakeMinBytes && size <= lakeMaxBytes &&
		dekOK && dek >= 1 && dek <= math.MaxUint32 &&
		sid == owner
}

// lakeSegment is object_lake._segment.
func lakeSegment(s string) bool {
	if s == "" || s == "." || s == ".." || strings.ContainsAny(s, "/\\") {
		return false
	}
	for _, r := range s {
		if r < 32 {
			return false
		}
	}
	return true
}

type manifest struct {
	cid   string
	parts []string
	tail  any
	sizes []int64
	coded bool
}

// parseManifest is transcript_multipart.Manifest.parse.
func parseManifest(m map[string]any) (manifest, bool) {
	cid, isStr := m["conversation_id"].(string)
	if !isStr || cid == "" || len(cid) > 256 || cid == "." || cid == ".." || strings.Contains(cid, "/") {
		return manifest{}, false
	}
	parts, partsOK := manifestParts(m["parts"])
	if !partsOK {
		return manifest{}, false
	}
	sizes, sizesOK := manifestSizes(m["decoded_sizes"], len(parts)+1)
	tail, hasTail := m["tail"]
	if !sizesOK || !hasTail || !validBlob(tail, maxPartBytes) {
		return manifest{}, false
	}
	codec := m["body_codec"]
	if codec == nil {
		return manifest{cid, parts, tail, sizes, false}, true
	}
	b, isBytes := tail.([]byte)
	if codec != encryptedBodyCodec || !isBytes || len(b) < minEncryptedBody {
		return manifest{}, false
	}
	return manifest{cid, parts, tail, sizes, true}, true
}

// manifestParts: 1 to 128 distinct lowercase sha256 hex ids.
func manifestParts(v any) ([]string, bool) {
	raw, isList := v.([]any)
	if !isList || len(raw) == 0 || len(raw) > maxParts {
		return nil, false
	}
	seen := map[string]bool{}
	parts := make([]string, len(raw))
	for i, p := range raw {
		s, isStr := p.(string)
		if !isStr || !digestPattern.MatchString(s) || seen[s] {
			return nil, false
		}
		seen[s], parts[i] = true, s
	}
	return parts, true
}

// manifestSizes: one decoded size per part and the tail; absent or null means 2 MiB each.
func manifestSizes(v any, n int) ([]int64, bool) {
	sizes := make([]int64, n)
	if v == nil {
		for i := range sizes {
			sizes[i] = maxDecodedPartBytes
		}
		return sizes, true
	}
	raw, isList := v.([]any)
	if !isList || len(raw) != n {
		return nil, false
	}
	for i, s := range raw {
		size, isInt := s.(int64)
		if !isInt || size <= 0 || size > maxDecodedPartBytes {
			return nil, false
		}
		sizes[i] = size
	}
	return sizes, true
}

// validBlob is transcript_multipart._blob.
func validBlob(v any, limit int) bool {
	switch b := v.(type) {
	case []byte:
		return len(b) > 0 && len(b) <= limit
	case string:
		return len(b) > 0 && len(b) < maxPartBytes && isASCII(b)
	}
	return false
}

func isASCII(s string) bool {
	for i := 0; i < len(s); i++ {
		if s[i] >= 0x80 {
			return false
		}
	}
	return true
}

func blobID(v any) string {
	var sum [32]byte
	switch b := v.(type) {
	case []byte:
		sum = sha256.Sum256(b)
	case string:
		sum = sha256.Sum256([]byte(b))
	}
	return hex.EncodeToString(sum[:])
}

// multipart is transcript_pointer.preload_pointer on a manifest: parse, load the parts, verify
// each against its id, and decode every part and then the tail into one segment list.
// The second result is MultipartSegments.part_ends: each part's cumulative end, tail last.
// unprovable reports a part whose JSON Python may load where Go cannot reproduce it exactly.
func multipart(c crypt.Codec, owner string, m map[string]any, pointer func(map[string]any) ([]any, error)) (segments []any, ends []int, ok, unprovable bool) {
	man, parsed := parseManifest(m)
	if !parsed || pointer == nil {
		return nil, nil, false, false
	}
	blobs, err := pointer(m)
	if err != nil || len(blobs) != len(man.parts) {
		return nil, nil, false, false
	}
	limit := maxPartBytes
	if man.coded {
		limit = maxAtomicBytes
	}
	for i, b := range blobs {
		if !validBlob(b, limit) || blobID(b) != man.parts[i] || (man.coded && !sealedBody(b)) {
			return nil, nil, false, false
		}
	}
	var aad []byte
	if man.coded {
		aad = MultipartAAD(owner, man.cid)
	}
	remaining := int64(maxDecodedBytes)
	for i, b := range append(blobs, man.tail) {
		part, used, decoded, partUnprovable := decodePart(c, owner, aad, b, min(remaining, man.sizes[i]))
		switch {
		case partUnprovable:
			// Python may load this part, but it still raises if a later part fails, so read
			// on: only a transcript every other part of which decodes is unprovable. used is
			// at most what Python counted, so a later part that fails here fails there too.
			unprovable = true
		case !decoded:
			return nil, nil, false, false
		}
		// Only a single authenticated turn may exceed the ordinary part limit.
		if raw, ok := b.([]byte); ok && len(raw) > maxPartBytes && decoded && len(part) != 1 {
			return nil, nil, false, false
		}
		remaining -= used
		segments = append(segments, part...)
		ends = append(ends, len(segments))
	}
	if unprovable {
		return nil, nil, false, true
	}
	return segments, ends, true, false
}

// sealedBody is the owner_encrypted_binary_v2 shape check: bytes of at least nonce, tag and
// one byte.
func sealedBody(v any) bool {
	b, ok := v.([]byte)
	return ok && len(b) >= minEncryptedBody
}

// MultipartAAD is transcript_multipart._body_aad: json.dumps([format, codec, uid, cid],
// separators=(',', ':')) with Python's default ASCII escaping.
func MultipartAAD(owner, cid string) []byte {
	var b strings.Builder
	b.WriteByte('[')
	for i, s := range []string{multipartFormat, encryptedBodyCodec, owner, cid} {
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

// decodePart is transcript_multipart._decode_part. aad is nil without a body codec.
func decodePart(c crypt.Codec, owner string, aad []byte, blob any, limit int64) (list []any, used int64, ok, unprovable bool) {
	data, opened, unprovable := openPart(c, owner, aad, blob)
	if !opened {
		return nil, 0, false, unprovable // a lenient-base64 part's size is unknown: 0
	}
	src := bytes.NewReader(data)
	z, err := zlib.NewReader(src)
	if err != nil {
		return nil, 0, false, false
	}
	decoded, err := io.ReadAll(io.LimitReader(z, limit+1))
	if err != nil || int64(len(decoded)) > limit {
		return nil, 0, false, false
	}
	// ReadAll ended at the stream's end inside the limit; Python also refuses bytes after it.
	if src.Len() != 0 {
		return nil, 0, false, false
	}
	parsed, err := PartJSON(decoded)
	if errors.Is(err, ErrUnprovable) {
		return nil, int64(len(decoded)), false, true
	}
	list, isList := parsed.([]any)
	if err != nil || !isList || !allMaps(list) {
		return nil, 0, false, false
	}
	return list, int64(len(decoded)), true, false
}

// openPart is the first half of _decode_part: the compressed bytes of a part. unprovable
// reports a ciphertext Python's lenient base64 may open where Go's does not.
func openPart(c crypt.Codec, owner string, aad []byte, blob any) (data []byte, ok, unprovable bool) {
	switch b := blob.(type) {
	case []byte:
		if aad == nil {
			return b, true, false
		}
		data, err := c.OpenBinaryAAD(owner, b, aad)
		return data, err == nil, false
	case string:
		if aad != nil {
			return nil, false, false
		}
		plain, err := decrypt(c, owner, b)
		if errors.Is(err, ErrUnprovable) {
			return nil, false, true
		}
		if err != nil || plain == b {
			return nil, false, false
		}
		data, err := fromHex(plain)
		return data, err == nil, false
	}
	return nil, true, false
}

// PartJSON is json.loads on a part's decoded bytes. Every other stored value is decoded as
// strict UTF-8 before json.loads; a part is not. json.detect_encoding reads a UTF-8 BOM, UTF-16
// or UTF-32, and the bytes are decoded with surrogatepass, which also accepts UTF-8-encoded
// surrogates (measured on Python 3.11.15: each of those loads, 0xFF and a second BOM raise).
func PartJSON(data []byte) (any, error) {
	switch {
	case bytes.HasPrefix(data, []byte{0xef, 0xbb, 0xbf}):
		data = data[3:] // utf-8-sig drops exactly one BOM
	case bytes.HasPrefix(data, []byte{0xff, 0xfe}), bytes.HasPrefix(data, []byte{0xfe, 0xff}),
		len(data) >= 4 && (data[0] == 0 || data[1] == 0),
		len(data) == 2 && (data[0] == 0 || data[1] == 0):
		return nil, ErrUnprovable // UTF-16 or UTF-32, which Go does not transcode
	}
	if !utf8.Valid(data) && utf8.Valid(withoutEncodedSurrogates(data)) {
		return nil, ErrUnprovable
	}
	return loadJSON(data)
}

// withoutEncodedSurrogates replaces each UTF-16 surrogate encoded as UTF-8 (ED A0-BF 80-BF),
// which only surrogatepass accepts, with one ASCII byte.
func withoutEncodedSurrogates(data []byte) []byte {
	out := make([]byte, 0, len(data))
	for i := 0; i < len(data); i++ {
		if data[i] == 0xed && i+2 < len(data) && data[i+1] >= 0xa0 && data[i+1] <= 0xbf &&
			data[i+2] >= 0x80 && data[i+2] <= 0xbf {
			out = append(out, '?')
			i += 2
			continue
		}
		out = append(out, data[i])
	}
	return out
}
