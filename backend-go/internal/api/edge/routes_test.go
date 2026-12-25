package edge

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestRoutesAreThePythonRoutes(t *testing.T) {
	t.Parallel()
	want := []string{
		"GET /v1/health", "HEAD /v1/health", "GET /v1/static-map", "GET /metrics",
		"GET /v1/jit/knowledge-ledger/prompt-snapshot", "GET /v1/jit/knowledge-ledger/mirror-snapshot",
		"GET /v1/jit/rollout-decision", "GET /v1/jit/trigger-snapshot", "POST /v1/jit/trigger-feedback",
		"POST /v1/jit/proactivity/reservations", "POST /v3/memories/{memory_id}/use",
		"GET /v1/frame-requests/temporary/{request_id}/image", "GET /v1/proactivity/feed",
		"POST /v1/proactivity/items/{item_id}/outcomes", "GET /v1/flags", "GET /v1/trends",
	}
	unit := Unit(newRig(t).ports)
	got := make([]string, len(unit.Routes))
	for i, route := range unit.Routes {
		got[i] = route.Method + " " + route.Pattern
	}
	if !equal(got, want) {
		t.Fatalf("routes:\n got %v\nwant %v", got, want)
	}
	if unit.Name != "edge" {
		t.Fatalf("unit name %q must equal its directory", unit.Name)
	}
}

func TestEveryRouteStatesAFullPolicy(t *testing.T) {
	t.Parallel()
	for _, route := range Unit(newRig(t).ports).Routes {
		p := route.Policy
		name := route.Method + " " + route.Pattern
		if len(p.Auth) == 0 || p.Deletion == "" || p.RateLimit.Name == "" || p.Timeout == "" ||
			p.MaxBodyBytes == 0 || p.Surface == "" || p.DataDomain == "" || route.Handle == nil {
			t.Errorf("%s: policy is not complete: %+v", name, p)
		}
		tenant := p.Auth[0].Kind() == apix.KindTenant
		if tenant != (p.Deletion == apix.GateEnforced) {
			t.Errorf("%s: a route with a tenant enforces the deletion gate and a route without has none: %+v", name, p)
		}
		if signed := p.Auth[0] == apix.AuthSignedToken; signed != (route.Verify != nil) {
			t.Errorf("%s: Verify is set exactly when the route authenticates by its own token", name)
		}
		if p.RateLimit.Name != "none" && (p.RateLimit.Max <= 0 || p.RateLimit.Window <= 0 || p.RateLimit.Outage != apix.OutageAllow) {
			t.Errorf("%s: a limited route states its numbers and serves through a limiter outage: %+v", name, p.RateLimit)
		}
	}
}

func TestOnlyTheOutcomeRouteReadsABody(t *testing.T) {
	t.Parallel()
	for _, route := range Unit(newRig(t).ports).Routes {
		reads := route.Policy.MaxBodyBytes != apix.BodyNone
		if reads != (route.Pattern == "/v1/proactivity/items/{item_id}/outcomes") {
			t.Errorf("%s %s: MaxBodyBytes = %d", route.Method, route.Pattern, route.Policy.MaxBodyBytes)
		}
	}
}

func TestRetiredAndStubRoutesAreMarkedDeprecated(t *testing.T) {
	t.Parallel()
	active := map[string]bool{
		"/v1/health": true, "/v1/static-map": true, "/metrics": true, "/v1/flags": true, "/v1/trends": true,
	}
	for _, route := range Unit(newRig(t).ports).Routes {
		if route.Policy.Deprecated == active[route.Pattern] {
			t.Errorf("%s %s: Deprecated = %v", route.Method, route.Pattern, route.Policy.Deprecated)
		}
	}
}

func TestReasonsAreListedOnceAndNoneIsTheShells(t *testing.T) {
	t.Parallel()
	seen := make(map[apix.Reason]bool)
	for _, reason := range apix.ShellReasons() {
		seen[reason] = true
	}
	for _, reason := range Reasons() {
		if seen[reason] {
			t.Errorf("reason %q is listed twice or belongs to the shell", reason)
		}
		seen[reason] = true
	}
	if len(Reasons()) != 15 || len(LockStates()) != 3 {
		t.Fatalf("closed sets changed: %d reasons, %d lock states", len(Reasons()), len(LockStates()))
	}
}
