package authfences

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/authfences/rules"
)

const (
	openaiFixture    = "fixture-openai"
	openaiFP         = "abc10b64de01bcad38879fff412aa64efd5fbdef29d079306e0789347c9ec6b7"
	anthropicFixture = "fixture-anthropic"
	anthropicFP      = "d0b1b32b29081617ab673e2d56cda7ee428a460f71ae8fd70dc6870db6e73118"
	rotatedFixture   = "fixture-next"
	rotatedFP        = "cb3aa06db7d4174f063b9f0e40ede1c72ff73e64a7842a8a24768ce6ee4e0918"
)

func TestFingerprintMatchesPython(t *testing.T) {
	t.Parallel()
	// Python hashlib and hmac over the Latin-1-decoded header encoded to UTF-8.
	const peppered = "d75bc5d9fe1633e84c21bb20bc26ef80d60febf8b45083d683fe6cb690b6622d"
	for _, tc := range []struct {
		name, raw, pepper string
		stored            rules.Fingerprint
		match             bool
	}{
		{"b7 plain", openaiFixture, "", openaiFP, true},
		{"b8 peppered", openaiFixture, "fixture-pepper", peppered, true},
		{"b8 accepts legacy with pepper", openaiFixture, "fixture-pepper", openaiFP, true},
		{"b8 no pepper rejects peppered", openaiFixture, "", peppered, false},
		{"b8 single-space pepper", openaiFixture, " ", "3335b07ac5955510ee963f12efdab41db4789753459bde17339d7e85e0c135ef", true},
		{"b8 single space is distinct from empty", openaiFixture, " ", peppered, false},
		{"b8 arbitrary ASCII mismatch", openaiFixture, "", "not-a-fingerprint", false},
		{"b16 Latin-1", "fixture-key\xe9\xff", "", "c9cf397c70a2ccbf258495fbee7cd833d11eebe91995b5d97611c1c8b4fe34fd", true},
		{"b16 Latin-1 with pepper", "fixture-key\xe9\xff", "fixture-pepper", "dcc3b3d7364e3a718403665123b70581070857879a5d520b0686de2f0c2c9c4e", true},
		{"b16 ASCII unchanged", "fixture-key", "", "66e7c82b49bb291dd09c8e020448311c4a7bb96aeb5c5db769f66812b13a50b5", true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := fingerprintMatches(tc.raw, tc.stored, tc.pepper); got != tc.match {
				t.Errorf("digest match = %v, want %v", got, tc.match)
			}
		})
	}
}
