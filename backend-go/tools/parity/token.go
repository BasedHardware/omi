package main

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"maps"
	"slices"
	"strings"
	"unicode/utf8"
)

const accessTokenField = "access_token"

// redactAccessToken only accepts a compact JWT from Go. It replaces the field
// before comparison so neither differences nor validation errors print the token.
func redactAccessToken(want, got *outcome) (*outcome, error) {
	if !hasRecordedJWT(want.Body) {
		return nil, fmt.Errorf("/body/access_token: Python recording needs a JWT digest and key names")
	}
	body, bodyOK := got.Body.(map[string]any)
	token, tokenOK := body[accessTokenField].(string)
	description, jwtOK := describeJWT(token)
	if !bodyOK || !tokenOK || !jwtOK {
		return nil, fmt.Errorf("/body/access_token: Go response needs a nonempty compact JWT")
	}
	redacted := *got
	redactedBody := maps.Clone(body)
	redactedBody[accessTokenField] = description
	redacted.Body = redactedBody
	return &redacted, nil
}

func hasRecordedJWT(value any) bool {
	body, bodyOK := value.(map[string]any)
	description, descriptionOK := body[accessTokenField].(map[string]any)
	digest, digestOK := description["sha256"].(string)
	if !bodyOK || !descriptionOK || !digestOK || len(digest) != sha256.Size*2 || digest != strings.ToLower(digest) {
		return false
	}
	if _, err := hex.DecodeString(digest); err != nil {
		return false
	}
	return len(description) == 3 && keyNames(description["header_keys"]) && keyNames(description["claim_keys"])
}

func keyNames(value any) bool {
	items, ok := value.([]any)
	if !ok {
		return false
	}
	var previous string
	for i, item := range items {
		name, ok := item.(string)
		if !ok || (i > 0 && name <= previous) {
			return false
		}
		previous = name
	}
	return true
}

func describeJWT(token string) (map[string]any, bool) {
	parts := strings.SplitN(token, ".", 4)
	if len(parts) != 3 {
		return nil, false
	}
	header, okHeader := jwtKeys(parts[0])
	claims, okClaims := jwtKeys(parts[1])
	if !okHeader || !okClaims || jwtSegment(parts[2]) == nil {
		return nil, false
	}
	digest := sha256.Sum256([]byte(token))
	return map[string]any{
		"sha256": hex.EncodeToString(digest[:]), "header_keys": header, "claim_keys": claims,
	}, true
}

func jwtSegment(segment string) []byte {
	raw, err := base64.RawURLEncoding.DecodeString(segment)
	if err != nil || len(raw) == 0 || base64.RawURLEncoding.EncodeToString(raw) != segment {
		return nil
	}
	return raw
}

func jwtKeys(segment string) ([]any, bool) {
	raw := jwtSegment(segment)
	var object map[string]json.RawMessage
	if !utf8.Valid(raw) || json.Unmarshal(raw, &object) != nil || object == nil {
		return nil, false
	}
	keys := slices.Sorted(maps.Keys(object))
	names := make([]any, len(keys))
	for i, name := range keys {
		names[i] = name
	}
	return names, true
}
