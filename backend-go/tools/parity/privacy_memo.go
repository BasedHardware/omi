package main

import (
	"fmt"
	"regexp"
)

var (
	privacyMemoPath    = regexp.MustCompile(`^batch_pipeline_privacy/[0-9a-f]{64}$`)
	privacyMemoVersion = regexp.MustCompile(`^[0-9a-f]{32}$`)
)

func (c *caseFile) alignPrivacyMemoVersion(want, got *outcome) error {
	switch c.When.Method + " " + c.When.Path {
	case "PATCH /v1/users/language", "PATCH /v1/users/onboarding",
		"PUT /v1/users/location-context-consent", "POST /v1/users/store-recording-permission":
	default:
		return fmt.Errorf("%s requires a users privacy memo write operation", rulePrivacyMemoVersion)
	}
	var path string
	for candidate := range want.FirestoreAfter {
		if privacyMemoPath.MatchString(candidate) {
			if path != "" {
				return fmt.Errorf("%s requires exactly one privacy document", rulePrivacyMemoVersion)
			}
			path = candidate
		}
	}
	python := memoVersionField(want.FirestoreAfter[path])
	draft := memoVersionField(got.FirestoreAfter[path])
	wantVersion, wantOK := python["stringValue"].(string)
	gotVersion, gotOK := draft["stringValue"].(string)
	if path == "" || !wantOK || !gotOK || !privacyMemoVersion.MatchString(wantVersion) || !privacyMemoVersion.MatchString(gotVersion) {
		return fmt.Errorf("%s requires lowercase 32-hex versions on both sides", rulePrivacyMemoVersion)
	}
	if prior, present := memoVersionField(c.Given.Firestore[path])["stringValue"]; present && (wantVersion == prior || gotVersion == prior) {
		return fmt.Errorf("%s requires both versions to rotate from the seeded prior version", rulePrivacyMemoVersion)
	}
	draft["stringValue"] = wantVersion
	return nil
}

func memoVersionField(value any) map[string]any {
	doc, ok := value.(map[string]any)
	if !ok {
		return nil
	}
	fields, ok := doc["fields"].(map[string]any)
	if !ok {
		return nil
	}
	token, ok := fields["memo_token"].(map[string]any)
	if !ok {
		return nil
	}
	return token
}
