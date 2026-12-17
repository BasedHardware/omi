package firebaseauth

import (
	"encoding/base64"
	"strings"
	"testing"
)

func TestExtractUnverifiedSubject(t *testing.T) {
	t.Parallel()
	head := b64json(t, map[string]any{"alg": "RS256", "kid": "a"})
	payload := func(v any) string { return head + "." + b64json(t, v) + ".c2ln" }
	cases := []struct {
		name string
		raw  string
		want string
		ok   bool
	}{
		{"valid sub", payload(map[string]any{"sub": "uid-1"}), "uid-1", true},
		{"unsigned still read", payload(map[string]any{"sub": "forged"}), "forged", true},
		{"128 characters", payload(map[string]any{"sub": strings.Repeat("u", 128)}), strings.Repeat("u", 128), true},
		{"empty", "", "", false},
		{"one part", "abc", "", false},
		{"two parts", head + "." + b64json(t, map[string]any{"sub": "u"}), "", false},
		{"four parts", payload(map[string]any{"sub": "u"}) + ".x", "", false},
		{"non-base64 payload", head + ".!!!.c2ln", "", false},
		{"padded base64", head + "." + base64.URLEncoding.EncodeToString([]byte(`{"sub":"u12"}`)) + ".c2ln", "", false},
		{"payload not json", head + "." + base64.RawURLEncoding.EncodeToString([]byte("nope")) + ".c2ln", "", false},
		{"missing sub", payload(map[string]any{"uid": "u"}), "", false},
		{"empty sub", payload(map[string]any{"sub": ""}), "", false},
		{"numeric sub", payload(map[string]any{"sub": 7}), "", false},
		{"null sub", payload(map[string]any{"sub": nil}), "", false},
		{"oversized sub", payload(map[string]any{"sub": strings.Repeat("u", 129)}), "", false},
		{"oversized token", head + "." + strings.Repeat("a", maxTokenLen) + ".c2ln", "", false},
	}
	for _, tc := range cases {
		got, ok := ExtractUnverifiedSubject(tc.raw)
		if got != tc.want || ok != tc.ok {
			t.Fatalf("%s: got (%q, %v), want (%q, %v)", tc.name, got, ok, tc.want, tc.ok)
		}
	}
}
