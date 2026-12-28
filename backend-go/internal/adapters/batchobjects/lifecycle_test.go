package batchobjects

import (
	"errors"
	"io"
	"net/http"
	"strings"
	"testing"
	"time"
)

func TestStagingIncidentWindow(t *testing.T) {
	t.Parallel()
	const bucket = "based-hardware-batch-pipeline-staging"
	const prefix = "batch-pipeline/batch_pipeline_prod/session-staging/"
	const rule = `{"lifecycle":{"rule":[{"action":{"type":"Delete"},"condition":{"age":14,"matchesPrefix":["` + prefix + `"]}}]}}`
	normal := strings.Replace(rule, "14", "7", 1)
	longer := strings.Replace(rule, "14", "21", 1)
	start := time.Date(2026, time.December, 22, 0, 0, 0, 0, time.UTC)
	oldCopy := time.Date(2027, time.January, 11, 14, 0, 0, 0, time.UTC)
	oldCheck := time.Date(2027, time.January, 27, 0, 0, 0, 0, time.UTC)
	end := time.Date(2027, time.February, 28, 0, 0, 0, 0, time.UTC)
	for _, tc := range []struct {
		test, name, path, policy string
		at                       time.Time
		ok                       bool
	}{
		{"before", bucket, prefix, rule, start.Add(-time.Nanosecond), false},
		{"start", bucket, prefix, rule, start, true},
		{"early rollback", bucket, prefix, normal, start, true},
		{"before old copy cutoff", bucket, prefix, rule, oldCopy.Add(-time.Nanosecond), true},
		{"after old copy cutoff", bucket, prefix, rule, oldCopy.Add(time.Nanosecond), true},
		{"before old check", bucket, prefix, longer, oldCheck.Add(-time.Nanosecond), true},
		{"at old check", bucket, prefix, rule, oldCheck, true},
		{"after old check", bucket, prefix, longer, oldCheck.Add(time.Nanosecond), true},
		{"after end", bucket, prefix, rule, end.Add(time.Nanosecond), false},
		{"seven days after end", bucket, prefix, normal, end.Add(time.Nanosecond), true},
		{"last instant", bucket, prefix, rule, end.Add(-time.Nanosecond), true},
		{"expired", bucket, prefix, rule, end, false},
		{"longer age", bucket, prefix, longer, end.Add(-time.Nanosecond), true},
		{"longer age expired", bucket, prefix, longer, end, false},
		{"longer age other bucket", "other", prefix, longer, start, false},
		{"restored", bucket, prefix, normal, end, true},
		{"other bucket", "other", prefix, rule, start, false},
		{"other prefix", bucket, "dev/", strings.Replace(rule, prefix, "dev/", 1), start, false},
		{"extra prefix", bucket, prefix, strings.Replace(rule, prefix, prefix+`","dev/`, 1), start, false},
		{"extra filter", bucket, prefix, strings.Replace(rule, "14", `14,"isLive":true`, 1), start, false},
		{"wrong age", bucket, prefix, strings.Replace(rule, "14", "13", 1), start, false},
		{"wrong action", bucket, prefix, strings.Replace(rule, "Delete", "SetStorageClass", 1), start, false},
		{"hold", bucket, prefix, `{"defaultEventBasedHold":true,` + rule[1:], start, false},
		{"soft delete", bucket, prefix, `{"softDeletePolicy":{"retentionDurationSeconds":"1"},` + rule[1:], start, false},
		{"retention", bucket, prefix, `{"retentionPolicy":{"isLocked":true},` + rule[1:], start, false},
	} {
		t.Run(tc.test, func(t *testing.T) {
			t.Parallel()
			resp := &http.Response{StatusCode: http.StatusOK, Body: io.NopCloser(strings.NewReader(tc.policy))}
			err := validateStagingLifecycle(resp, tc.name, tc.path, tc.at)
			if tc.ok && err != nil || !tc.ok && !errors.Is(err, ErrStagingLifecycle) {
				t.Fatalf("want accepted=%t, got %v", tc.ok, err)
			}
		})
	}
}
