package devtail

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestRouteInventory(t *testing.T) {
	expected := map[string]bool{
		"GET /v1/dev/user/memories/vector/search":             true,
		"POST /v1/dev/user/memories":                          true,
		"POST /v1/dev/user/memories/batch":                    true,
		"DELETE /v1/dev/user/memories/{memory_id}":            true,
		"PATCH /v1/dev/user/memories/{memory_id}":             true,
		"POST /v1/dev/user/action-items":                      true,
		"POST /v1/dev/user/action-items/batch":                true,
		"DELETE /v1/dev/user/action-items/{action_item_id}":   true,
		"PATCH /v1/dev/user/action-items/{action_item_id}":    true,
		"DELETE /v1/dev/user/conversations/{conversation_id}": true,
		"PATCH /v1/dev/user/conversations/{conversation_id}":  true,
		"POST /v1/dev/user/goals":                             true,
		"PATCH /v1/dev/user/goals/{goal_id}":                  true,
		"PATCH /v1/dev/user/goals/{goal_id}/progress":         true,
		"DELETE /v1/dev/user/goals/{goal_id}":                 true,
		"GET /v1/dev/user/conversations/search":               true,
		"GET /v1/dev/user/memories/search":                    true,
		"POST /v1/dev/keys":                                   true,
		"DELETE /v1/dev/keys/{key_id}":                        true,
	}
	u := Unit(nil)
	for _, r := range u.Routes {
		key := r.Method + " " + r.Pattern
		if !expected[key] {
			t.Fatalf("duplicate or unexpected route %s", key)
		}
		delete(expected, key)
		if r.Policy.Deletion != apix.GateEnforced || r.Policy.Surface != apix.SurfaceDeveloperAPI {
			t.Fatal(key)
		}
		if strings.HasPrefix(r.Pattern, root) && r.Policy.Auth[0] != apix.AuthDevAPIKey {
			t.Fatal(key)
		}
	}
	if len(expected) != 0 {
		t.Fatal(expected)
	}
}

func TestInvalidBodies(t *testing.T) {
	for _, tc := range []struct {
		resource, method, body string
		batch                  bool
	}{
		{"memories", post, `{"content":" "}`, false},
		{"memories", post, `{"content":"` + strings.Repeat("🦊", 501) + `"}`, false},
		{"memories", post, `{"content":"x","category":"bogus"}`, false},
		{"memories", patch, `{"visibility":"shared"}`, false},
		{"memories", patch, `{"tags":[1]}`, false},
		{"memories", post, `{"memories":[` + strings.Repeat(`{"content":"x"},`, 25) + `{"content":"x"}]}`, true},
		{"action_items", post, `{"action_items":[` + strings.Repeat(`{"description":"x"},`, 50) + `{"description":"x"}]}`, true},
		{"action_items", patch, `{"due_at":"never"}`, false},
		{"action_items", patch, `{"completed":null}`, false},
		{"conversations", patch, `{"title":"   "}`, false},
		{"conversations", patch, `{"discarded":1}`, false},
		{"goals", post, `{"title":"x","goal_type":"unknown"}`, false},
		{"goals", patch, `{"desired_outcome":null}`, false},
		{"goals", patch, `{"success_criteria":null}`, false},
		{"goals", patch, `{"current_value":null}`, false},
		{"goals", patch, `{}`, false},
		{"keys", post, `{"scopes":[]}`, false},
		{"keys", post, `{"name":"name","scopes":[42]}`, false},
		{"keys", post, `{`, false},
	} {
		_, bad := decodeChange(apix.Input{Body: []byte(tc.body)}, Change{Resource: tc.resource, Method: tc.method, Batch: tc.batch})
		if bad == nil || bad.Status != 422 {
			t.Errorf("%s %s: %v", tc.method, tc.resource, bad)
		}
	}
}

func TestScopeDefaults(t *testing.T) {
	r := resource{name: "memories"}
	for _, tc := range []struct {
		scopes      []string
		read, write bool
	}{
		{nil, true, false}, {[]string{}, false, false}, {[]string{"memories:write"}, false, true}, {[]string{"goals:write"}, false, false},
	} {
		c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner", Class: apix.AuthDevAPIKey, Scopes: tc.scopes}})
		if r.allowed(c, "read") != tc.read || r.allowed(c, "write") != tc.write {
			t.Fatal(tc.scopes)
		}
	}
}

func TestSearchValidation(t *testing.T) {
	for _, tc := range []struct {
		values map[string]string
		status int
	}{
		{map[string]string{}, 422},
		{map[string]string{"query": " "}, 400},
		{map[string]string{"query": "a", "limit": "-1"}, 422},
		{map[string]string{"query": "a", "limit": "two"}, 422},
		{map[string]string{"query": "a", "start_date": "2026-12-10T00:00:00Z", "end_date": "2026-12-09T00:00:00Z"}, 400},
		{map[string]string{"query": "a", "end_date": "unknown"}, 422},
	} {
		in := apix.Input{Query: func(name string) []string {
			if s, ok := tc.values[name]; ok {
				return []string{s}
			}
			return nil
		}}
		if _, bad := decodeSearch(in, true, false); bad == nil || bad.Status != tc.status {
			t.Fatal(tc.values, bad)
		}
	}
}
