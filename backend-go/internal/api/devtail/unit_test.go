package devtail

import (
	"slices"
	"testing"
)

func TestKeyScopeValidation(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		body   string
		mcp    bool
		status int
	}{
		{`{"name":"n","scopes":[]}`, true, 400},
		{`{"name":"n","scopes":[]}`, false, 0},
		{`{"name":"n","scopes":["other"]}`, false, 400},
		{`{"name":"n","scopes":[3]}`, false, 422},
		{`{"name":"omi_dev_0123456789abcdef0123456789abcdef"}`, false, 422},
		{`{"name":"n","scopes":["b","a","b"]}`, true, 0},
	} {
		k, bad := decode([]byte(tc.body), []string{"b", "a"}, []string{"b"}, tc.mcp)
		if bad != nil && bad.Status != tc.status || bad == nil && tc.status != 0 {
			t.Errorf("%s: %v", tc.body, bad)
		}
		if bad == nil && tc.mcp && !slices.Equal(k.scopes, []string{"a", "b"}) {
			t.Error(k)
		}
	}
}
