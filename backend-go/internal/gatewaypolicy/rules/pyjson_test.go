package rules

import (
	"encoding/json"
	"testing"
)

// escaped spells a JSON unicode escape without writing one in this file.
func escaped(hex string) string {
	return string(rune(0x5c)) + "u" + hex
}

func TestEncodeJSONMatchesPython(t *testing.T) {
	compactASCII := JSONStyle{Compact: true, ASCII: true}
	cases := []struct {
		name  string
		value any
		style JSONStyle
		want  string
	}{
		{"object keys are sorted", map[string]any{"b": false, "a": nil}, compactASCII, `{"a":null,"b":false}`},
		{"the default separators have spaces", []any{json.Number("1"), map[string]any{"a": "b"}}, JSONStyle{ASCII: true}, `[1, {"a": "b"}]`},
		{"quotes, backslashes and controls are escaped", "a\"b\\c\n\t\r\b\f\x00\x1f", compactASCII, `"a\"b\\c\n\t\r\b\f\u0000\u001f"`},
		{"non-ASCII is escaped in ASCII mode", "é你", compactASCII, `"` + escaped("00e9") + escaped("4f60") + `"`},
		{"characters beyond the BMP become surrogate pairs", "😀", compactASCII, `"` + escaped("d83d") + escaped("de00") + `"`},
		{"DEL is escaped in ASCII mode", "\x7f", compactASCII, `"\u007f"`},
		{"non-ASCII is kept outside ASCII mode", "é你😀\x7f", JSONStyle{Compact: true}, "\"é你😀\x7f\""},
		{"an integer literal is kept", json.Number("123456789012345678901234567890"), compactASCII, "123456789012345678901234567890"},
		{"minus zero as an integer is zero", json.Number("-0"), compactASCII, "0"},
		{"a float keeps one decimal", json.Number("1.0"), compactASCII, "1.0"},
		{"a float is written in its shortest form", json.Number("1.50"), compactASCII, "1.5"},
		{"an exponent literal is a float", json.Number("1E2"), compactASCII, "100.0"},
		{"a large float uses an exponent from 1e16", json.Number("1e16"), compactASCII, "1e+16"},
		{"a float just below 1e16 is written out", json.Number("1e15"), compactASCII, "1000000000000000.0"},
		{"a small float uses an exponent below 1e-4", json.Number("0.00001"), compactASCII, "1e-05"},
		{"a float of 1e-4 is written out", json.Number("0.0001"), compactASCII, "0.0001"},
		{"minus zero as a float keeps its sign", json.Number("-0.0"), compactASCII, "-0.0"},
		{"a float beyond the range is Infinity", json.Number("1e999"), compactASCII, "Infinity"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := EncodeJSON(tc.value, tc.style); got != tc.want {
				t.Errorf("EncodeJSON = %s, want %s", got, tc.want)
			}
		})
	}
}

func TestEstimatedPrefixTokensCountsCharactersNotBytes(t *testing.T) {
	// [[{"content":"你你你你","role":"system"}],null] is 43 characters and 51 bytes.
	prefix := []any{map[string]any{"role": "system", "content": "你你你你"}}
	if got := EstimatedPrefixTokens(prefix, nil); got != 43/4 {
		t.Errorf("EstimatedPrefixTokens = %d, want %d", got, 43/4)
	}
}
