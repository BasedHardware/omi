package main

import (
	"strings"
	"testing"
)

func TestPhoneSealedFieldsRequireTheDocumentOwner(t *testing.T) {
	t.Parallel()
	const synthetic = "KmgUdx1DkBpgK8E90x9uJ/0I5ARSXkSbctvE5gCuxYq3UzlQRNhcHw=="
	for _, tc := range []struct {
		name, owner, envelope string
		valid                 bool
	}{
		{"valid", "uid-test-1", synthetic, true},
		{"different owner", "uid-test-2", synthetic, false},
		{"invalid nonce or tag", "uid-test-1", "X" + synthetic[1:], false},
		{"empty", "uid-test-1", "", false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			field := map[string]any{"stringValue": tc.envelope}
			fields := map[string]any{"phone_number": field}
			err := digestPhoneField(fields, "phone_number", tc.owner)
			if (err == nil) != tc.valid {
				t.Fatalf("authenticated envelope validity mismatch: %v", err)
			}
			if tc.valid {
				result, ok := field["stringValue"].(string)
				if !ok || !strings.HasPrefix(result, "sha256:") || len(result) != len("sha256:")+64 {
					t.Fatal("the comparator must retain only the plaintext digest")
				}
			}
		})
	}
}
