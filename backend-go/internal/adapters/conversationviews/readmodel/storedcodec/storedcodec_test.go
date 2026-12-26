package storedcodec

import (
	"bytes"
	"compress/zlib"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"math"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// Every case is synthetic and read from the Python oracle on origin/main; each name is the
// golden tap it becomes once readmodel.LoadTaps exists (storedcodec-<form>-<state>).

const owner = "owner-a"

var codec = crypt.New("synthetic-test-secret-at-least-32-bytes")

const segJSON = `[{"id":"s1","text":"hello","start":0,"end":1.5,"speaker_id":2}]`

func segments() []any {
	return []any{map[string]any{"id": "s1", "text": "hello", "start": int64(0), "end": 1.5, "speaker_id": int64(2)}}
}

func deflate(t *testing.T, raw string) []byte {
	t.Helper()
	var b bytes.Buffer
	z := zlib.NewWriter(&b)
	if _, err := z.Write([]byte(raw)); err != nil {
		t.Fatal(err)
	}
	if err := z.Close(); err != nil {
		t.Fatal(err)
	}
	return b.Bytes()
}

func seal(t *testing.T, uid, plain string) string {
	t.Helper()
	s, err := codec.Seal(uid, []byte(plain))
	if err != nil {
		t.Fatal(err)
	}
	return s
}

func sealHexZlib(t *testing.T, uid, raw string) string {
	t.Helper()
	return seal(t, uid, hex.EncodeToString(deflate(t, raw)))
}

// tamper changes the envelope's first base64 character, which is part of the nonce.
func tamper(envelope string) string {
	if envelope[0] == 'A' {
		return "B" + envelope[1:]
	}
	return "A" + envelope[1:]
}

func id(b any) string {
	var sum [32]byte
	switch v := b.(type) {
	case []byte:
		sum = sha256.Sum256(v)
	case string:
		sum = sha256.Sum256([]byte(v))
	}
	return hex.EncodeToString(sum[:])
}

func lakePointer(uid string) map[string]any {
	digest := strings.Repeat("ab", 32)
	return map[string]any{
		"bucket": "lake", "key": "v1/spaces/" + uid + "/transcript/c1/" + digest, "sha256": digest,
		"bytes": int64(100), "class": "transcript", "dek_version": int64(1),
	}
}

func without(m map[string]any, key string) map[string]any {
	out := map[string]any{}
	for k, v := range m {
		if k != key {
			out[k] = v
		}
	}
	return out
}

func with(m map[string]any, key string, v any) map[string]any {
	out := without(m, key)
	out[key] = v
	return out
}

func TestTranscript(t *testing.T) {
	part1 := deflate(t, `[{"id":"p1","text":"a"}]`)
	part2 := sealHexZlib(t, owner, `[{"id":"p2","text":"b"}]`)
	tail := deflate(t, `[{"id":"t","text":"c"}]`)
	manifest := map[string]any{
		"format": multipartFormat, "conversation_id": "c1",
		"parts": []any{id(part1), id(part2)}, "tail": tail,
	}
	parts := func(blobs ...any) func(map[string]any) ([]any, error) {
		return func(map[string]any) ([]any, error) { return blobs, nil }
	}
	multipartOK := []any{
		map[string]any{"id": "p1", "text": "a"},
		map[string]any{"id": "p2", "text": "b"},
		map[string]any{"id": "t", "text": "c"},
	}
	enh := func(raw any, compressed bool) map[string]any {
		return map[string]any{"data_protection_level": "enhanced", "transcript_segments": raw, "transcript_segments_compressed": compressed}
	}
	std := func(raw any, compressed any) map[string]any {
		return map[string]any{"data_protection_level": "standard", "transcript_segments": raw, "transcript_segments_compressed": compressed}
	}
	empty := []any{}

	cases := []struct {
		name    string
		fields  map[string]any
		pointer func(map[string]any) ([]any, error)
		form    readmodel.TranscriptForm
		outcome readmodel.TranscriptOutcome
		want    []any
	}{
		{"storedcodec-absent", map[string]any{"data_protection_level": "enhanced"}, nil, formAbsent, outcomeOK, nil},
		{"storedcodec-standard-inline-ok", std(segments(), false), nil, formInline, outcomeOK, segments()},
		{"storedcodec-standard-compressed-ok", std(deflate(t, segJSON), true), nil, formCompressed, outcomeOK, segments()},
		{"storedcodec-standard-compressed-flag-truthy-int", std(deflate(t, segJSON), int64(1)), nil, formCompressed, outcomeOK, segments()},
		{"storedcodec-standard-compressed-corrupt", std([]byte("not zlib"), true), nil, formCompressed, outcomeDropped, nil},
		{"storedcodec-standard-compressed-truncated", std(deflate(t, segJSON)[:10], true), nil, formCompressed, outcomeDropped, nil},
		{"storedcodec-standard-compressed-not-list", std(deflate(t, `{"a":1}`), true), nil, formCompressed, outcomeDropped, nil},
		{"storedcodec-standard-compressed-not-objects", std(deflate(t, `[1]`), true), nil, formCompressed, outcomeDropped, nil},
		{"storedcodec-standard-compressed-bad-utf8", std(deflate(t, "[\"\xff\"]"), true), nil, formCompressed, outcomeDropped, nil},
		{"storedcodec-standard-compressed-trailing-bytes", std(append(deflate(t, segJSON), 'x'), true), nil, formCompressed, outcomeOK, segments()},
		{"storedcodec-standard-bytes-uncompressed", std(deflate(t, segJSON), false), nil, formCompressed, outcomeUnavailable, nil},
		{"storedcodec-standard-encrypted-string", std(sealHexZlib(t, owner, segJSON), true), nil, formEncrypted, outcomeUnavailable, nil},
		{"storedcodec-standard-null", std(nil, false), nil, formInline, outcomeUnavailable, nil},
		{"storedcodec-enhanced-inline-ok", enh(segments(), false), nil, formInline, outcomeOK, segments()},
		{"storedcodec-enhanced-encrypted-zlib-ok", enh(sealHexZlib(t, owner, segJSON), true), nil, formEncrypted, outcomeOK, segments()},
		{"storedcodec-enhanced-encrypted-uppercase-hex-ok", enh(seal(t, owner, strings.ToUpper(hex.EncodeToString(deflate(t, segJSON)))), true), nil, formEncrypted, outcomeOK, segments()},
		{"storedcodec-enhanced-encrypted-spaced-hex-ok", enh(seal(t, owner, " 78\n"+hex.EncodeToString(deflate(t, segJSON))[2:]), true), nil, formEncrypted, outcomeOK, segments()},
		{"storedcodec-enhanced-encrypted-json-ok", enh(seal(t, owner, segJSON), false), nil, formEncrypted, outcomeOK, segments()},
		{"storedcodec-enhanced-encrypted-other-owner", enh(sealHexZlib(t, "owner-b", segJSON), true), nil, formEncrypted, outcomeEmpty, empty},
		{"storedcodec-enhanced-encrypted-tampered", enh(tamper(sealHexZlib(t, owner, segJSON)), true), nil, formEncrypted, outcomeEmpty, empty},
		{"storedcodec-enhanced-encrypted-bad-hex", enh(seal(t, owner, "zz"), true), nil, formEncrypted, outcomeEmpty, empty},
		{"storedcodec-enhanced-encrypted-bad-zlib", enh(seal(t, owner, "00ff"), true), nil, formEncrypted, outcomeEmpty, empty},
		{"storedcodec-enhanced-encrypted-bad-json", enh(seal(t, owner, "[{"), false), nil, formEncrypted, outcomeEmpty, empty},
		{"storedcodec-enhanced-encrypted-empty-string", enh("", true), nil, formEncrypted, outcomeEmpty, empty},
		{"storedcodec-enhanced-plaintext-json-string", enh(segJSON, false), nil, formEncrypted, outcomeOK, segments()},
		{"storedcodec-enhanced-encrypted-not-list", enh(seal(t, owner, `{"a":1}`), false), nil, formEncrypted, outcomeUnavailable, nil},
		{"storedcodec-enhanced-compressed-bytes-ok", enh(deflate(t, segJSON), true), nil, formCompressed, outcomeOK, segments()},
		{"storedcodec-enhanced-compressed-bytes-corrupt", enh([]byte("nope"), true), nil, formCompressed, outcomeEmpty, empty},
		{"storedcodec-enhanced-bytes-uncompressed", enh(deflate(t, segJSON), false), nil, formCompressed, outcomeUnavailable, nil},
		{"storedcodec-multipart-ok", std(manifest, true), parts(part1, part2), formMultipart, outcomeOK, multipartOK},
		{"storedcodec-multipart-ok-enhanced", enh(manifest, true), parts(part1, part2), formMultipart, outcomeOK, multipartOK},
		{"storedcodec-multipart-blob-absent", std(manifest, true), parts(part1, nil), formMultipart, outcomeUnavailable, nil},
		{"storedcodec-multipart-corrupt-part-id", std(manifest, true), parts(part2, part1), formMultipart, outcomeUnavailable, nil},
		{"storedcodec-multipart-corrupt-part-body", std(with(manifest, "parts", []any{id([]byte("x"))}), true), parts([]byte("x")), formMultipart, outcomeUnavailable, nil},
		{"storedcodec-multipart-corrupt-trailing-bytes", std(with(manifest, "parts", []any{id(append(deflate(t, `[]`), 0))}), true), parts(append(deflate(t, `[]`), 0)), formMultipart, outcomeUnavailable, nil},
		{"storedcodec-multipart-corrupt-over-decoded-size", std(with(manifest, "decoded_sizes", []any{int64(2), int64(100), int64(100)}), true), parts(part1, part2), formMultipart, outcomeUnavailable, nil},
		{"storedcodec-multipart-corrupt-undecryptable-part", std(with(manifest, "parts", []any{id(sealHexZlib(t, "owner-b", `[]`))}), true), parts(sealHexZlib(t, "owner-b", `[]`)), formMultipart, outcomeUnavailable, nil},
		{"storedcodec-multipart-corrupt-manifest", std(without(manifest, "tail"), true), parts(part1, part2), formMultipart, outcomeUnavailable, nil},
		{"storedcodec-multipart-load-error", std(manifest, true), func(map[string]any) ([]any, error) { return nil, errors.New("deadline") }, formMultipart, outcomeUnavailable, nil},
		{"storedcodec-multipart-encrypted-body-codec", std(with(with(manifest, "body_codec", encryptedBodyCodec), "tail", bytes.Repeat([]byte{1}, 40)), true), parts(part1, part2), formMultipart, outcomeUnavailable, nil},
		{"storedcodec-lake-valid", std(lakePointer(owner), true), nil, formLake, outcomeUnavailable, nil},
		{"storedcodec-lake-foreign-owner", std(lakePointer("owner-b"), true), nil, formLake, outcomeEmpty, empty},
		{"storedcodec-lake-malformed", std(without(lakePointer(owner), "dek_version"), true), nil, formLake, outcomeEmpty, empty},
		{"storedcodec-lake-empty-map", enh(map[string]any{}, true), nil, formLake, outcomeEmpty, empty},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got := Transcript(codec, owner, tc.fields, tc.pointer)
			if got.Form != tc.form || got.Outcome != tc.outcome || !same(got.Segments, tc.want) {
				t.Fatalf("got %s/%s %#v, want %s/%s %#v", got.Form, got.Outcome, got.Segments, tc.form, tc.outcome, tc.want)
			}
		})
	}
}

func TestTranscriptCopiesInlineSegments(t *testing.T) {
	stored := segments()
	got := Transcript(codec, owner, map[string]any{"transcript_segments": stored}, nil)
	edited, ok := got.Segments[0].(map[string]any)
	original, ok2 := stored[0].(map[string]any)
	if !ok || !ok2 {
		t.Fatal("segment is not an object")
	}
	edited["text"] = "edited"
	if original["text"] != "hello" {
		t.Fatal("a decoded segment aliases the stored document")
	}
}

// TestRevealJSON covers the four sidecars inline, compressed (bytes, standard) and encrypted
// (sealed hex of zlib, enhanced), plus each failure _reveal_json_value raises on.
func TestRevealJSON(t *testing.T) {
	sidecars := []struct {
		name, raw string
		value     any
	}{
		{"user_corrections", `[{"segment_index":0,"before":"a","after":"b","undone":false}]`,
			[]any{map[string]any{"segment_index": int64(0), "before": "a", "after": "b", "undone": false}}},
		{"manual_speaker_assignments", `{"s1":{"person_id":"p1","is_user":false}}`,
			map[string]any{"s1": map[string]any{"person_id": "p1", "is_user": false}}},
		{"speaker_match_scores", `{"s1":[{"person_id":"p1","score":0.75}],"n":1e400}`,
			map[string]any{"s1": []any{map[string]any{"person_id": "p1", "score": 0.75}}, "n": math.Inf(1)}},
		{"translation_materializations", `{"s1":{"es":{"source":"ab","translation":"cd"}}}`,
			map[string]any{"s1": map[string]any{"es": map[string]any{"source": "ab", "translation": "cd"}}}},
	}
	for _, s := range sidecars {
		for _, form := range []struct {
			name       string
			raw        any
			compressed bool
		}{
			{"inline", s.value, true},
			{"compressed", deflate(t, s.raw), true},
			{"encrypted", sealHexZlib(t, owner, s.raw), true},
			{"encrypted-uncompressed", seal(t, owner, s.raw), false},
		} {
			t.Run("storedcodec-"+s.name+"-"+form.name, func(t *testing.T) {
				got, err := RevealJSON(codec, owner, form.raw, form.compressed)
				if err != nil || !same(got, s.value) {
					t.Fatalf("got %#v, %v; want %#v", got, err, s.value)
				}
			})
		}
	}

	failures := []struct {
		name       string
		raw        any
		compressed bool
	}{
		{"other-owner", sealHexZlib(t, "owner-b", `{}`), true},
		{"tampered", tamper(sealHexZlib(t, owner, `{}`)), true},
		{"bad-json", seal(t, owner, `{`), false},
		{"trailing-json", seal(t, owner, `{} {}`), false},
		{"bad-zlib", []byte("nope"), true},
		{"bytes-uncompressed", deflate(t, `{}`), false},
		{"null", nil, true},
		{"number", int64(3), true},
		{"empty-string", "", true},
	}
	for _, f := range failures {
		t.Run("storedcodec-reveal-"+f.name, func(t *testing.T) {
			got, err := RevealJSON(codec, owner, f.raw, f.compressed)
			if !errors.Is(err, ErrUndecodable) || got != nil {
				t.Fatalf("got %#v, %v; want ErrUndecodable", got, err)
			}
		})
	}

	// A plaintext (never encrypted) JSON string decodes through decrypt's fallback.
	got, err := RevealJSON(codec, owner, `{"a":[1,2.5]}`, false)
	if err != nil || !same(got, map[string]any{"a": []any{int64(1), 2.5}}) {
		t.Fatalf("plaintext fallback: got %#v, %v", got, err)
	}
}

// same compares decoded values by type and content; a nil list differs from an empty one.
func same(a, b any) bool {
	switch x := a.(type) {
	case map[string]any:
		y, ok := b.(map[string]any)
		if !ok || len(x) != len(y) {
			return false
		}
		for k, v := range x {
			w, ok := y[k]
			if !ok || !same(v, w) {
				return false
			}
		}
		return true
	case []any:
		y, ok := b.([]any)
		if !ok || len(x) != len(y) || (x == nil) != (y == nil) {
			return false
		}
		for i := range x {
			if !same(x[i], y[i]) {
				return false
			}
		}
		return true
	}
	return a == b
}

// TestBlobAbsent: with the prod lake bucket unset, Python raises before fetching a lake
// object, so no row reads as None for a missing blob.
func TestBlobAbsent(t *testing.T) {
	for _, f := range []map[string]any{{"transcript_segments": lakePointer(owner)}, {"transcript_segments": segments()}, {}} {
		if BlobAbsent(readmodel.Stored{ID: "c1", Fields: f}) {
			t.Fatalf("blob absent for %v", f)
		}
	}
}
