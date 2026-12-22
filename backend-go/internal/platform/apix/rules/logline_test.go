package rules_test

import (
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// D6: the line has a fixed set of keys, and the function has no input that could carry a
// uid, a path, a header or a body.
func TestLogFieldsAreAFixedSetOfKeys(t *testing.T) {
	t.Parallel()
	keys := func(fields []rules.Field) []string {
		out := make([]string, len(fields))
		for i, field := range fields {
			out[i] = field.Key
		}
		return out
	}
	base := rules.LogFacts{RequestID: "r1", Unit: "edge", Route: "/v1/x/{id}", Method: "GET", Status: 200, Reason: "ok", DurationMillis: 12}
	if got := keys(rules.LogFields(base)); !slices.Equal(got, []string{"request_id", "unit", "route", "method", "status", "reason", "duration_ms"}) {
		t.Fatalf("keys for an anonymous request = %v", got)
	}
	full := base
	full.TenantHash, full.Auth, full.Undeclared = "abc123", "firebase_user", true
	if got := keys(rules.LogFields(full)); !slices.Equal(got, []string{"request_id", "unit", "route", "method", "status", "reason", "duration_ms", "tenant", "auth", "undeclared_reason"}) {
		t.Fatalf("keys for an authenticated request = %v", got)
	}
	for _, field := range rules.LogFields(full) {
		if field.Key == "route" && field.Value != "/v1/x/{id}" {
			t.Fatalf("route field = %v: it must be the pattern", field.Value)
		}
	}
}

func TestMethodLabelIsBounded(t *testing.T) {
	t.Parallel()
	for method, want := range map[string]string{"GET": "GET", "DELETE": "DELETE", "OPTIONS": "OPTIONS", "PROPFIND": "other", "get": "other", "": "other"} {
		if got := rules.MethodLabel(method); got != want {
			t.Errorf("MethodLabel(%q) = %q, want %q", method, got, want)
		}
	}
}

func TestLogMethodIsBounded(t *testing.T) {
	t.Parallel()
	for method, want := range map[string]string{"GET": "GET", "private-client-value": "other"} {
		fields := rules.LogFields(rules.LogFacts{Method: method})
		if !slices.Contains(fields, rules.Field{Key: "method", Value: want}) {
			t.Errorf("logged fields for %q = %v, want method %q", method, fields, want)
		}
	}
}
