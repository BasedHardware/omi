package main

import (
	"encoding/base64"
	"strings"
)

func tokenSelftest() (int, []string) {
	const header = "{\"typ\":\"JWT\",\"alg\":\"HS256\"}"
	const claims = "{\"sub\":\"uid-test-token\",\"iat\":123}"
	const signature = "fixture signature"
	encode := func(header, claims, signature string) string {
		return strings.Join([]string{
			base64.RawURLEncoding.EncodeToString([]byte(header)),
			base64.RawURLEncoding.EncodeToString([]byte(claims)),
			base64.RawURLEncoding.EncodeToString([]byte(signature)),
		}, ".")
	}
	description := map[string]any{
		"sha256":      "584c0d5c987c7284fa26ee8d5af098e428697a26ba2d00b698af1ed7a771008c",
		"header_keys": []any{"alg", "typ"},
		"claim_keys":  []any{"iat", "sub"},
	}
	one := &caseFile{
		Normalize: []string{ruleAccessTokenDigest},
		Then:      &outcome{Status: 200, Body: map[string]any{accessTokenField: description}},
	}
	got := &outcome{Status: 200, Body: map[string]any{accessTokenField: encode(header, claims, signature)}}
	if clean, err := one.compare(got, window{}); err != nil || len(clean.differences) != 0 {
		return 1, []string{"access-token-digest: the original token did not compare cleanly"}
	}
	tests := []struct {
		name      string
		body      any
		malformed bool
	}{
		{"changed header", map[string]any{accessTokenField: encode(strings.Replace(header, "HS256", "HS512", 1), claims, signature)}, false},
		{"changed claim", map[string]any{accessTokenField: encode(header, strings.Replace(claims, "123", "124", 1), signature)}, false},
		{"changed signature", map[string]any{accessTokenField: encode(header, claims, "different signature")}, false},
		{"different serialization", map[string]any{accessTokenField: encode(header, claims+" ", signature)}, false},
		{"malformed token", map[string]any{accessTokenField: "malformed"}, true},
		{"empty token", map[string]any{accessTokenField: ""}, true},
		{"missing token", map[string]any{}, true},
		{"redacted value", map[string]any{accessTokenField: description}, true},
	}
	var missed []string
	for _, test := range tests {
		got.Body = test.body
		result, err := one.compare(got, window{})
		if test.malformed && err != nil {
			continue
		}
		if !test.malformed && err == nil && len(result.differences) == 1 &&
			result.differences[0].Pointer == "/body/access_token/sha256" {
			continue
		}
		missed = append(missed, "access-token-digest: "+test.name+" was not distinguished")
	}
	return len(tests), missed
}
