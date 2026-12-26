package userdatawrite

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestRoutes(t *testing.T) {
	seen := map[string]bool{}
	for _, r := range append(Unit(nil).Routes, ImportUnit(nil).Routes...) {
		key := r.Method + " " + r.Pattern
		if seen[key] || r.Policy.Effect != apix.EffectMutation || r.Policy.Deletion != apix.GateEnforced || r.Handle == nil {
			t.Fatal(key)
		}
		seen[key] = true
	}
	if !seen["POST /v3/memory-imports/batch"] || len(seen) != 2 {
		t.Fatal(seen)
	}
}

func TestValidation(t *testing.T) {
	for _, raw := range []string{`{"source_type":"  "}`, `{"source_type":"files","items":[{}]}`, `{"source_type":"x","items":[` + strings.Repeat(`{"title":"a"},`, 100) + `{"title":"a"}]}`} {
		_, bad := importBody(Command{Op: "import", Fields: Document{}}, []byte(raw))
		if bad == nil || bad.Status != 422 {
			t.Fatalf("expected validation failure, got %v", bad)
		}
	}
}
