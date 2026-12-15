package storedcodec

import (
	"errors"
	"strings"
	"testing"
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
