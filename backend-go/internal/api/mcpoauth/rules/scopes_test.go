package rules

import (
	"maps"
	"slices"
	"strings"
	"testing"
)

// The generated table keeps backend/config/mcp_scopes.py's invariants. Whether it matches that file is
// backend/tests/unit/test_mcp_go_registry_gen.py's job.
func TestScopeTable(t *testing.T) {
	if got := SupportedScopes(); !slices.Equal(got, append(DefaultScopes(), OptInScopes()...)) {
		t.Fatalf("supported %v is not default + opt-in", got)
	}
	var reads []string
	for _, scope := range DefaultScopes() {
		if strings.HasSuffix(scope, ".read") {
			reads = append(reads, scope)
		}
	}
	if !slices.Equal(ReadOnlyScopes(), reads) {
		t.Fatalf("read-only %v is not every default *.read scope %v", ReadOnlyScopes(), reads)
	}
	for _, scope := range OptInScopes() {
		if slices.Contains(DefaultScopes(), scope) || slices.Contains(ReadOnlyScopes(), scope) {
			t.Fatalf("opt-in scope %s is granted by default", scope)
		}
	}
	connectors := Connectors()
	if names := slices.Sorted(maps.Keys(connectors)); !slices.Equal(names, slices.Sorted(slices.Values(ConnectorNames()))) {
		t.Fatalf("connector names %v", names)
	}
	for name, c := range connectors {
		for _, scopes := range [][]string{c.RequiredScopes, c.DefaultScopes} {
			if scopes == nil || len(scopes) > 0 && !slices.Equal(scopes, ReadOnlyScopes()) {
				t.Fatalf("connector %s scopes %v: want none or every read-only scope", name, scopes)
			}
		}
		if c.ClientIDs == nil {
			t.Fatalf("connector %s has nil client ids", name)
		}
	}
}
