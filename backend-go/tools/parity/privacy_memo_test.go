package main

import (
	"strings"
	"testing"
)

func TestNormalizePrivacyMemoVersion(t *testing.T) {
	path := "batch_pipeline_privacy/" + strings.Repeat("d", 64)
	prior := strings.Repeat("a", 32)
	python := strings.Repeat("b", 32)
	draft := strings.Repeat("c", 32)
	doc := func(version string, schema string) map[string]any {
		return map[string]any{"fields": map[string]any{
			"memo_token":  map[string]any{"stringValue": version},
			"memo_schema": map[string]any{"integerValue": schema},
		}}
	}
	for _, tc := range []struct {
		name, python, draft, method, schema string
		invalid, differs                    bool
	}{
		{"different rotated", python, draft, "PUT", "1", false, false},
		{"identical rotated", python, python, "PUT", "1", false, false},
		{"non-hex Python", strings.Repeat("z", 32), draft, "PUT", "1", true, false},
		{"uppercase Go", python, strings.ToUpper(draft), "PUT", "1", true, false},
		{"short Go", python, draft[:31], "PUT", "1", true, false},
		{"unrotated Python", prior, draft, "PUT", "1", true, false},
		{"unrotated Go", python, prior, "PUT", "1", true, false},
		{"both unrotated", prior, prior, "PUT", "1", true, false},
		{"wrong operation", python, draft, "GET", "1", true, false},
		{"schema stays different", python, draft, "PUT", "2", false, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			c := &caseFile{
				When:      when{Method: tc.method, Path: "/v1/users/location-context-consent"},
				Given:     given{Firestore: map[string]map[string]any{path: doc(prior, "1")}},
				Normalize: []string{rulePrivacyMemoVersion},
			}
			want := &outcome{FirestoreAfter: map[string]any{path: doc(tc.python, "1")}}
			got := &outcome{FirestoreAfter: map[string]any{path: doc(tc.draft, tc.schema)}}
			want, got, err := c.normalize(want, got, window{})
			if (err != nil) != tc.invalid {
				t.Fatalf("normalize error = %v, want error %t", err, tc.invalid)
			}
			if err == nil {
				diffs := compareOutcome(want, got).differences
				if (len(diffs) > 0) != tc.differs {
					t.Fatalf("differences = %v, want differences %t", diffs, tc.differs)
				}
			}
		})
	}
}
