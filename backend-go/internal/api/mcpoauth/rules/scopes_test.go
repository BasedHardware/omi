package rules

import (
	"maps"
	"slices"
	"strings"
	"testing"
	"time"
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

func TestEffectiveKeyScopesForInventoryAndAuth(t *testing.T) {
	preset := []any{"memories.read", "action_items.read", "goals.read", "conversations.read"}
	before := time.Date(2026, 12, 13, 23, 59, 59, 0, time.UTC)
	want := ReadOnlyScopes()
	slices.Sort(want)
	if !slices.Equal(EffectiveKeyScopes(preset, true, before), want) {
		t.Fatal("legacy inventory and auth must use all reads")
	}
	if len(EffectiveKeyScopes(append(preset, 42), true, before)) != 4 || len(EffectiveKeyScopes(preset, true, time.Time{})) != 4 {
		t.Fatal("ambiguous preset widened")
	}
}
