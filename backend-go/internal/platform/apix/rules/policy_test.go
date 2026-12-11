package rules_test

import (
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

func userAuth() []rules.AuthFact {
	return []rules.AuthFact{{Name: "firebase_user", Kind: rules.KindTenant, HasAuthenticator: true}}
}

func goodRoute() rules.RouteFacts {
	return rules.RouteFacts{
		Method: "POST", Pattern: "/v1/things/{id}", HasHandler: true,
		Auth: userAuth(), Gate: rules.GateEnforced, GateKnown: true,
		RateName: "things:write", RateSubject: rules.SubjectUID, RateOutage: "fail_open",
		RateSubjectKnown: true, RateOutageKnown: true, RateMax: 10, RateWindow: time.Hour,
		TimeoutKnown: true, TimeoutHasDuration: true, MaxBodyBytes: 1 << 20,
		SurfaceKnown: true, DomainKnown: true, Headers: []string{"X-App-Platform"},
	}
}

func TestValidateRoute(t *testing.T) {
	t.Parallel()
	service := []rules.AuthFact{{Name: "admin_key", Kind: rules.KindService, HasAuthenticator: true}}
	public := []rules.AuthFact{{Name: "none", Kind: rules.KindService, Public: true}}
	signed := []rules.AuthFact{{Name: "signed_token", Kind: rules.KindEither, Signed: true}}
	noLimit := func(f *rules.RouteFacts) {
		f.RateName, f.RateSubject, f.RateOutage, f.RateMax, f.RateWindow = rules.NoLimitName, rules.SubjectNone, rules.OutageNone, 0, 0
	}
	cases := []struct {
		name string
		edit func(*rules.RouteFacts)
		// want is a fragment of the one expected problem; "" means the route mounts.
		want string
	}{
		{"a fully stated route mounts", func(*rules.RouteFacts) {}, ""},
		{"a public route with no gate and no limit mounts", func(f *rules.RouteFacts) { f.Auth, f.Gate = public, rules.GateNone; noLimit(f) }, ""},
		{"a route with no body mounts with BodyNone", func(f *rules.RouteFacts) { f.MaxBodyBytes = -1 }, ""},
		{"a signed-link route with its verifier mounts", func(f *rules.RouteFacts) { f.Auth, f.HasVerifier = signed, true; noLimit(f) }, ""},
		{"an admin route with no tenant mounts with GateNone", func(f *rules.RouteFacts) { f.Auth, f.Gate = service, rules.GateNone; noLimit(f) }, ""},
		{"the deletion-status route may leave the gate open", func(f *rules.RouteFacts) { f.Gate, f.DomainIsAuth = rules.GateOpen, true }, ""},

		{"a body bound of zero does not mount", func(f *rules.RouteFacts) { f.MaxBodyBytes = 0 }, "MaxBodyBytes is zero"},
		{"a negative body bound other than BodyNone does not mount", func(f *rules.RouteFacts) { f.MaxBodyBytes = -2 }, "MaxBodyBytes is negative"},
		{"no auth does not mount", func(f *rules.RouteFacts) { f.Auth = nil; f.Gate = rules.GateNone; noLimit(f) }, "Policy.Auth is empty"},
		{"an unknown auth class does not mount", func(f *rules.RouteFacts) { f.Auth = append(userAuth(), rules.AuthFact{Name: "x"}) }, "not an auth class"},
		{"a class listed twice does not mount", func(f *rules.RouteFacts) { f.Auth = append(userAuth(), userAuth()...) }, "twice"},
		{"a class with no authenticator does not mount", func(f *rules.RouteFacts) { f.Auth = []rules.AuthFact{{Name: "mcp_key", Kind: rules.KindTenant}} }, "no authenticator was given for mcp_key"},
		{"AuthNone beside another mechanism does not mount", func(f *rules.RouteFacts) { f.Auth = append(userAuth(), public...); noLimit(f) }, "AuthNone cannot be combined"},
		{"a signed-link route without a verifier does not mount", func(f *rules.RouteFacts) { f.Auth = signed; noLimit(f) }, "needs Route.Verify"},
		{"a verifier without the signed class does not mount", func(f *rules.RouteFacts) { f.HasVerifier = true }, "no AuthSignedToken"},
		{"an unset gate does not mount", func(f *rules.RouteFacts) { f.GateKnown = false }, "Policy.Deletion is unset"},
		{"a tenant route may not skip the gate", func(f *rules.RouteFacts) { f.Gate = rules.GateNone }, "must declare GateEnforced or GateOpen"},
		{"a route with no tenant may not declare a gate", func(f *rules.RouteFacts) { f.Auth = service; noLimit(f) }, "must declare GateNone"},
		{"an open gate outside the auth domain does not mount", func(f *rules.RouteFacts) { f.Gate = rules.GateOpen }, "GateOpen is only for"},
		{"an unset rate limit does not mount", func(f *rules.RouteFacts) { f.RateName = "" }, "Policy.RateLimit is unset"},
		{"a rate subject outside the closed set does not mount", func(f *rules.RouteFacts) { f.RateSubjectKnown = false }, "outside the closed sets"},
		{"a named limit with no maximum does not mount", func(f *rules.RouteFacts) { f.RateMax = 0 }, "Max must be at least 1"},
		{"a named limit with a sub-second window does not mount", func(f *rules.RouteFacts) { f.RateWindow = 1500 * time.Millisecond }, "whole number of seconds"},
		{"a named limit with no outage behaviour does not mount", func(f *rules.RouteFacts) { f.RateOutage = rules.OutageNone }, "needs a subject and an outage"},
		{"an edited NoRateLimit does not mount", func(f *rules.RouteFacts) { noLimit(f); f.RateMax = 3 }, "NoRateLimit() unchanged"},
		{"a per-uid limit on a route a service can call does not mount", func(f *rules.RouteFacts) { f.Auth = append(userAuth(), service...) }, "SubjectUID needs every accepted mechanism"},
		{"an unset timeout does not mount", func(f *rules.RouteFacts) { f.TimeoutKnown = false }, "Policy.Timeout is unset"},
		{"a timeout class with no configured duration does not mount", func(f *rules.RouteFacts) { f.TimeoutHasDuration = false }, "no positive duration"},
		{"an unset surface does not mount", func(f *rules.RouteFacts) { f.SurfaceKnown = false }, "Policy.Surface"},
		{"an unset data domain does not mount", func(f *rules.RouteFacts) { f.DomainKnown = false }, "Policy.DataDomain"},
		{"a handler may not read the Authorization header", func(f *rules.RouteFacts) { f.Headers = []string{"Authorization"} }, "credential header authorization"},
		{"a handler may not read the admin key header", func(f *rules.RouteFacts) { f.Headers = []string{"X-Admin-Key"} }, "credential header x-admin-key"},
		{"a header listed twice does not mount", func(f *rules.RouteFacts) { f.Headers = []string{"X-A", "x-a"} }, "twice"},
		{"a missing handler does not mount", func(f *rules.RouteFacts) { f.HasHandler = false }, "needs a handler"},
		{"OPTIONS belongs to the shell", func(f *rules.RouteFacts) { f.Method = "OPTIONS" }, "method must be one of"},
		{"a pattern must start with a slash", func(f *rules.RouteFacts) { f.Pattern = "v1/things" }, "pattern must start with /"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			route := goodRoute()
			tc.edit(&route)
			problems := rules.ValidateRoute(route)
			if tc.want == "" {
				if len(problems) != 0 {
					t.Fatalf("refused: %v", problems)
				}
				return
			}
			if len(problems) != 1 || !strings.Contains(problems[0], tc.want) {
				t.Fatalf("problems = %q, want exactly one containing %q", problems, tc.want)
			}
		})
	}
}

// D4: a zero Policy states nothing, and every missing statement is reported at once.
func TestValidateRouteReportsEveryGapOfAZeroPolicy(t *testing.T) {
	t.Parallel()
	problems := rules.ValidateRoute(rules.RouteFacts{Method: "GET", Pattern: "/v1/x", HasHandler: true})
	joined := strings.Join(problems, "\n")
	for _, want := range []string{"Policy.Auth is empty", "Policy.Deletion is unset", "Policy.RateLimit is unset", "Policy.Timeout is unset", "MaxBodyBytes is zero", "Policy.Surface", "Policy.DataDomain"} {
		if !strings.Contains(joined, want) {
			t.Errorf("a zero Policy is not refused for %q; problems:\n%s", want, joined)
		}
	}
}

func TestValidateReasons(t *testing.T) {
	t.Parallel()
	shell := []string{"ok", "unknown", "panic"}
	cases := []struct {
		name string
		unit []string
		want string
	}{
		{"a declared set of lower-case tokens is accepted", []string{"not_found", "conflict_2"}, ""},
		{"a unit with no reasons is refused", nil, "declares no reasons"},
		{"a reason declared twice is refused", []string{"not_found", "not_found"}, "declared twice"},
		{"a reason the shell reserves is refused", []string{"unknown"}, "reserved by the shell"},
		{"an empty reason is refused", []string{""}, "not a lower-case token"},
		{"a reason with a capital letter is refused", []string{"NotFound"}, "not a lower-case token"},
		{"a reason with a space is refused", []string{"not found"}, "not a lower-case token"},
		{"a reason starting with a digit is refused", []string{"4xx"}, "not a lower-case token"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			problems := rules.ValidateReasons(tc.unit, shell)
			if tc.want == "" {
				if len(problems) != 0 {
					t.Fatalf("refused: %v", problems)
				}
				return
			}
			if len(problems) != 1 || !strings.Contains(problems[0], tc.want) {
				t.Fatalf("problems = %q, want one containing %q", problems, tc.want)
			}
		})
	}
}

func TestSeriesUnitNameAndSameLimit(t *testing.T) {
	t.Parallel()
	if got := rules.Series(4, 6, 21); got != 108 {
		t.Fatalf("Series = %d: each route can carry each unit reason and each shell reason", got)
	}
	for name, want := range map[string]bool{"action-items": true, "edge": true, "v3": true, "": false, "Edge": false, "3d": false, "a_b": false, "a b": false} {
		if got := rules.ValidUnitName(name); got != want {
			t.Errorf("ValidUnitName(%q) = %v", name, got)
		}
	}
	a, b := goodRoute(), goodRoute()
	if !rules.SameLimit(a, b) {
		t.Fatal("two identical declarations disagree")
	}
	b.RateMax = 11
	if rules.SameLimit(a, b) {
		t.Fatal("two declarations of one policy with different maximums agree")
	}
	b = goodRoute()
	b.RateWindow = time.Minute
	if rules.SameLimit(a, b) {
		t.Fatal("two declarations of one policy with different windows agree")
	}
}

func TestRouteLocalOutageRequiresAgreement(t *testing.T) {
	a, b := goodRoute(), goodRoute()
	a.RateOutage = "fail_open"
	b.RateOutage = "fail_closed"
	if rules.SameLimit(a, b) {
		t.Fatal("inconsistent outage accepted by default")
	}
	a.RouteLocalOutage = true
	if rules.SameLimit(a, b) {
		t.Fatal("one-sided opt-in accepted")
	}
	b.RouteLocalOutage = true
	if !rules.SameLimit(a, b) {
		t.Fatal("different responses for one counter refused")
	}
	b.RateMax++
	if rules.SameLimit(a, b) {
		t.Fatal("opt-in allowed different counter limits")
	}
}
