package storedcodec

import (
	"errors"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
)

// Where Python's decoders accept more than Go's, Go refuses with ErrUnprovable and the
// transcript answers unavailable; it never serves a guess.
func TestUnprovableValues(t *testing.T) {
	envelope := seal(t, owner, segJSON)
	cases := []struct {
		name, plain string // plain is sealed for owner unless raw is set
		raw         string
	}{
		{name: "nan-literal", plain: `[{"id":"s1","text":"a","start":NaN}]`},
		{name: "infinity-literal", plain: `[{"id":"s1","text":"a","start":-Infinity}]`},
		{name: "int-beyond-int64", plain: `[{"id":"s1","text":"a","start":12345678901234567890123}]`},
		{name: "lone-surrogate", plain: `[{"id":"s1","text":"\ud800"}]`},
		{name: "lone-low-surrogate", plain: `[{"id":"s1","text":"x\udc00"}]`},
		{name: "nesting-beyond-500", plain: "[" + strings.Repeat("[", 500) + strings.Repeat("]", 500) + "]"},
		{name: "lenient-base64-trailing-junk", raw: envelope + "!"},
	}
	for _, tc := range cases {
		raw := tc.raw
		if raw == "" {
			raw = seal(t, owner, tc.plain)
		}
		t.Run("storedcodec-unprovable-"+tc.name, func(t *testing.T) {
			got := Transcript(codec, owner, map[string]any{"data_protection_level": "enhanced", "transcript_segments": raw}, nil)
			if got.Outcome != outcomeUnprovable || got.Segments != nil {
				t.Fatalf("transcript: got %s with %v", got.Outcome, got.Segments)
			}
			if v, err := RevealJSON(codec, owner, raw, false); !errors.Is(err, ErrUnprovable) || v != nil {
				t.Fatalf("reveal: got %v, %v", v, err)
			}
		})
	}
	// Go's base64 skips \r and \n as Python's does, so a wrapped envelope decrypts on both.
	wrapped := Transcript(codec, owner, map[string]any{"data_protection_level": "enhanced", "transcript_segments": envelope[:8] + "\n" + envelope[8:]}, nil)
	if wrapped.Outcome != outcomeOK || !same(wrapped.Segments, segments()) {
		t.Fatalf("wrapped envelope: got %s", wrapped.Outcome)
	}
	// A standard compressed blob Python would parse is unprovable: not dropped, and not a Python raise.
	got := Transcript(codec, owner, map[string]any{"transcript_segments": deflate(t, `[{"start":NaN}]`), "transcript_segments_compressed": true}, nil)
	if got.Outcome != outcomeUnprovable {
		t.Fatalf("standard NaN: got %s", got.Outcome)
	}
}

// The edges of each refusal still decode as Python does.
func TestProvableEdges(t *testing.T) {
	cases := []struct {
		name, plain string
		want        any
	}{
		{"surrogate-pair", `["😀"]`, []any{"😀"}},
		{"escaped-backslash-u", `["\\ud800"]`, []any{`\ud800`}},
		{"nan-inside-string", `["NaN"]`, []any{"NaN"}},
		{"int64-max", `[9223372036854775807]`, []any{int64(9223372036854775807)}},
		{"nesting-500", strings.Repeat("[", 500) + strings.Repeat("]", 500), nil},
	}
	for _, tc := range cases {
		t.Run("storedcodec-provable-"+tc.name, func(t *testing.T) {
			v, err := RevealJSON(codec, owner, seal(t, owner, tc.plain), false)
			if err != nil || (tc.want != nil && !same(v, tc.want)) {
				t.Fatalf("got %#v, %v; want %#v", v, err, tc.want)
			}
		})
	}
}

// A multipart part is json.loads on bytes, not on strict UTF-8 (measured on Python 3.11.15):
// a UTF-8 BOM, UTF-16 and a UTF-8-encoded surrogate load, 0xFF raises. An unprovable part
// followed by a part that fails is unavailable, because Python raises on the later part.
func TestMultipartPartJSON(t *testing.T) {
	t.Parallel()
	part := deflate(t, `[{"id":"p1","text":"a"}]`)
	utf16 := []byte{0xff, 0xfe}
	for _, r := range `[{"id":"t"}]` {
		utf16 = append(utf16, byte(r), 0)
	}
	cases := []struct {
		name    string
		part    []byte
		tail    string
		outcome readmodel.TranscriptOutcome
	}{
		{"storedcodec-multipart-tail-utf8-bom-ok", part, "\xef\xbb\xbf" + `[{"id":"t"}]`, outcomeOK},
		{"storedcodec-multipart-tail-double-bom", part, "\xef\xbb\xbf\xef\xbb\xbf[]", outcomeUnavailable},
		{"storedcodec-multipart-tail-encoded-surrogate", part, "[{\"t\":\"\xed\xa0\x80\"}]", outcomeUnprovable},
		{"storedcodec-multipart-tail-utf16", part, string(utf16), outcomeUnprovable},
		{"storedcodec-multipart-tail-bad-utf8", part, "[{\"t\":\"\xff\"}]", outcomeUnavailable},
		{"storedcodec-multipart-unprovable-part-then-corrupt-tail", deflate(t, `[{"t":NaN}]`), "[{", outcomeUnavailable},
		{"storedcodec-multipart-unprovable-part-then-ok-tail", deflate(t, `[{"t":NaN}]`), `[{"id":"t"}]`, outcomeUnprovable},
		{"storedcodec-multipart-utf16-part-then-corrupt-tail", deflate(t, string(utf16)), "[{", outcomeUnavailable},
		{"storedcodec-multipart-corrupt-part-then-utf16-tail", deflate(t, "[{"), string(utf16), outcomeUnavailable},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			m := map[string]any{
				"format": multipartFormat, "conversation_id": "c1",
				"parts": []any{id(tc.part)}, "tail": deflate(t, tc.tail),
			}
			pointer := func(map[string]any) ([]any, error) { return []any{tc.part}, nil }
			got := Transcript(codec, owner, map[string]any{"transcript_segments": m}, pointer)
			if got.Outcome != tc.outcome {
				t.Fatalf("outcome %s, want %s", got.Outcome, tc.outcome)
			}
			if tc.outcome == outcomeOK {
				want := []any{map[string]any{"id": "p1", "text": "a"}, map[string]any{"id": "t"}}
				if !readmodeltest.Same(got.Segments, want) || !slices.Equal(got.PartEnds, []int{1, 2}) {
					t.Fatalf("segments %#v ends %v", got.Segments, got.PartEnds)
				}
			}
		})
	}
}
