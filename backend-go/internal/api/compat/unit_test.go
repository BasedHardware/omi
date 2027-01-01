package compat

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestListParameters(t *testing.T) {
	q := map[string][]string{"from": {"1700000000"}, "to": {"2026-01-02 12:34:56+0000"}, "limit": {"0", "1.0"}, "cursor": {"a_B-1"}}
	in := apix.Input{Query: func(k string) []string { return q[k] }}
	if bad := listIssues(in); len(bad) != 0 {
		t.Fatal(bad)
	}
	q["limit"] = []string{"0"}
	q["cursor"] = []string{strings.Repeat("a", 201)}
	if bad := listIssues(in); len(bad) != 2 || bad[0].Type != "greater_than_equal" || bad[1].Type != "string_too_long" {
		t.Fatal(bad)
	}
}

func TestSpeakerSelection(t *testing.T) {
	const body = `{"selections":[{"conversation_id":"c","segment_ids":["s"],"speaker_id":"1"}],"tapped_line":{"conversation_id":"c","segment_id":"s"},"is_user":"yes"}`
	if bad := bodyIssues([]byte(body), true); len(bad) != 0 {
		t.Fatal(bad)
	}
	for _, invalid := range []string{strings.Replace(body, `"is_user"`, `"person_id":"p","is_user"`, 1), strings.Replace(body, `"s"]`, `"other"]`, 1)} {
		if bad := bodyIssues([]byte(invalid), true); len(bad) != 1 || bad[0].Type != "value_error" {
			t.Fatal(bad)
		}
	}
}
