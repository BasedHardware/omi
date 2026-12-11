package main

import (
	"strings"
	"testing"
)

func TestFailedGoTestRequiresANamedFailure(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, events, want string
	}{
		{"assertion", "{\"Action\":\"run\",\"Test\":\"TestPlan\"}\n{\"Action\":\"fail\",\"Test\":\"TestPlan\"}", "TestPlan"},
		{"package failed to build", "{\"Action\":\"fail\",\"FailedBuild\":\"adapter\"}", ""},
		{"passed", "{\"Action\":\"pass\",\"Test\":\"TestPlan\"}", ""},
		{"skipped", "{\"Action\":\"skip\",\"Test\":\"TestPlan\"}", ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got, err := failedGoTest(strings.NewReader(tc.events))
			if err != nil || got != tc.want {
				t.Fatalf("failed test = %q, %v; want %q", got, err, tc.want)
			}
		})
	}
}
