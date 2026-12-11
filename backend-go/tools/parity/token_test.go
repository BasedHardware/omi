package main

import (
	"strings"
	"testing"
)

func TestAccessTokenSelftestExercisesTheRawResponse(t *testing.T) {
	t.Parallel()
	applied, missed := tokenSelftest()
	if applied != 8 || len(missed) != 0 {
		t.Fatalf("access token selftest applied %d, missed %v", applied, missed)
	}
}

func TestAccessTokenRejectsRawRecordingsWithoutEchoingTheValue(t *testing.T) {
	t.Parallel()
	const raw = "sensitive fixture value"
	got := &outcome{Status: 200, Body: map[string]any{accessTokenField: raw}}
	one := caseFile{Normalize: []string{ruleAccessTokenDigest}, Then: got}
	if _, err := one.compare(got, window{}); err == nil || strings.Contains(err.Error(), raw) {
		t.Fatalf("unredacted recording: %v", err)
	}
	one.ExpectGo = got
	if _, err := one.compare(got, window{}); err == nil || !strings.Contains(err.Error(), "Python recording") {
		t.Fatalf("Go expectation override: %v", err)
	}
	one.Normalize = nil
	if compared, err := one.compare(got, window{}); err != nil || len(compared.differences) != 0 {
		t.Fatal("an ordinary exact comparison changed")
	}
}
