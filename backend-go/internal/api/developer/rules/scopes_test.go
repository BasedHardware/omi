package rules_test

import (
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer/rules"
)

func TestScopeGrantDistinguishesLegacyFromAnExplicitEmptyGrant(t *testing.T) {
	t.Parallel()
	legacy, valid := rules.Scopes(nil)
	if !valid || legacy != nil || !rules.HasScope(legacy, "goals:read") || rules.HasScope(legacy, "profile:read") {
		t.Fatalf("legacy grant = %#v, valid = %t", legacy, valid)
	}
	empty, valid := rules.Scopes([]any{})
	if !valid || empty == nil || rules.HasScope(empty, "goals:read") {
		t.Fatalf("empty grant = %#v, valid = %t", empty, valid)
	}
	scopes, valid := rules.Scopes([]any{"profile:read", false, "unknown:read", "goals:read", "profile:read"})
	if valid || !slices.Equal(scopes, []string{"goals:read", "profile:read"}) {
		t.Fatalf("normalized grant = %#v, reusable = %t", scopes, valid)
	}
}
