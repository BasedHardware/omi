package apix_test

import (
	"errors"
	"log/slog"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// mountProblems mounts a unit on a fresh server and returns why it was refused.
func mountProblems(t *testing.T, unit apix.Unit, options ...benchOption) []string {
	t.Helper()
	b := newServer(t, options...)
	err := b.server.Mount(unit)
	if err == nil {
		return nil
	}
	refused, ok := errors.AsType[*apix.MountError](err)
	if !ok {
		t.Fatalf("Mount returned %T, want *apix.MountError", err)
	}
	if refused.Unit != unit.Name || !strings.Contains(err.Error(), unit.Name) {
		t.Fatalf("the refusal does not name the unit: %v", err)
	}
	// Nothing of a refused unit is served.
	for _, r := range unit.Routes {
		if !strings.HasPrefix(r.Pattern, "/") || strings.ContainsAny(r.Pattern, "{ ") {
			continue
		}
		if got := b.do(t, request{method: r.Method, path: r.Pattern, uid: testUID}); got.Code != http.StatusNotFound && got.Code != http.StatusMethodNotAllowed {
			t.Fatalf("a refused unit's route %s %s answered %d", r.Method, r.Pattern, got.Code)
		}
	}
	return refused.Problems
}

func wantOneProblem(t *testing.T, problems []string, fragment string) {
	t.Helper()
	if len(problems) != 1 || !strings.Contains(problems[0], fragment) {
		t.Fatalf("problems = %q, want exactly one containing %q", problems, fragment)
	}
}

// D4 policy-or-no-mount: a route with a zero Policy states nothing and does not mount.
func TestD4MountRefusesZeroPolicy(t *testing.T) {
	t.Parallel()
	problems := mountProblems(t, unitOf(apix.Route{Method: "GET", Pattern: "/v1/things", Handle: echo}))
	joined := strings.Join(problems, "\n")
	for _, want := range []string{"Policy.Auth is empty", "Policy.Deletion is unset", "Policy.RateLimit is unset", "Policy.Timeout is unset", "MaxBodyBytes is zero", "Policy.Surface", "Policy.DataDomain"} {
		if !strings.Contains(joined, want) {
			t.Errorf("a zero Policy was not refused for %q:\n%s", want, joined)
		}
	}
	for _, problem := range problems {
		if !strings.HasPrefix(problem, "GET /v1/things: ") {
			t.Errorf("problem %q does not name its route", problem)
		}
	}
}

// D4: one implementation per mechanism, and a route whose mechanism has none does not mount.
func TestD4MountRefusesAClassWithNoAuthenticator(t *testing.T) {
	t.Parallel()
	policy := userPolicy()
	policy.Auth = []apix.AuthClass{apix.AuthMCPKey}
	wantOneProblem(t, mountProblems(t, unitOf(route("GET", "/v1/things", policy, echo))), "no authenticator was given for mcp_key")
}

// D9 bounded-everything: a route with no body bound does not mount.
func TestD9MountRefusesZeroBodyBound(t *testing.T) {
	t.Parallel()
	policy := userPolicy()
	policy.MaxBodyBytes = 0
	wantOneProblem(t, mountProblems(t, unitOf(route("POST", "/v1/things", policy, echo))), "MaxBodyBytes is zero")
}

// D9: a route whose deadline class has no duration does not mount.
func TestD9MountRefusesATimeoutClassWithNoDuration(t *testing.T) {
	t.Parallel()
	policy := userPolicy()
	policy.Timeout = apix.TimeoutSyncJob
	dropSyncJob := withConfig(func(cfg *apix.Config) {
		cfg.Timeouts = map[apix.TimeoutClass]time.Duration{apix.TimeoutDefault: time.Minute}
	})
	wantOneProblem(t, mountProblems(t, unitOf(route("POST", "/v1/things", policy, echo)), dropSyncJob), "no positive duration")
}

// D3 closed-reasons: a unit declares its reasons, and a malformed declaration does not mount.
func TestD3MountRefusesUndeclaredReasons(t *testing.T) {
	t.Parallel()
	good := route("GET", "/v1/things", userPolicy(), echo)
	cases := []struct {
		name    string
		reasons []apix.Reason
		want    string
	}{
		{"a unit that declares no reasons", nil, "declares no reasons"},
		{"a reason declared twice", []apix.Reason{reasonNotFound, reasonNotFound}, "declared twice"},
		{"a reason the shell reserves", []apix.Reason{apix.ReasonUnknown}, "reserved by the shell"},
		{"a reason that is not a metric-safe token", []apix.Reason{"Not Found"}, "not a lower-case token"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			unit := apix.Unit{Name: "things", Routes: []apix.Route{good}, Reasons: tc.reasons}
			wantOneProblem(t, mountProblems(t, unit), tc.want)
		})
	}
}

func TestMountRefusesADuplicateMethodAndPattern(t *testing.T) {
	t.Parallel()
	same := route("GET", "/v1/things/{id}", userPolicy(), echo)
	wantOneProblem(t, mountProblems(t, unitOf(same, same)), "already mounted")

	b := newBench(t, unitOf(same))
	second := apix.Unit{Name: "others", Routes: []apix.Route{same}, Reasons: []apix.Reason{reasonNotFound}}
	refused, ok := errors.AsType[*apix.MountError](b.server.Mount(second))
	if !ok {
		t.Fatal("a second unit took a mounted method and pattern")
	}
	wantOneProblem(t, refused.Problems, "already mounted")
	if err := b.server.Mount(unitOf(route("POST", "/v1/other", userPolicy(), echo))); err == nil {
		t.Fatal("a unit was mounted twice under one name")
	}
}

func TestMountRefusesPatternsTheMuxCannotTellApart(t *testing.T) {
	t.Parallel()
	a := route("GET", "/v1/things/{id}/parts", userPolicy(), echo)
	overlapping := route("GET", "/v1/things/special/{part}", userPolicy(), echo)
	wantOneProblem(t, mountProblems(t, unitOf(a, overlapping)), "overlaps another route")
	malformed := route("GET", "/v1/things/{id", userPolicy(), echo)
	wantOneProblem(t, mountProblems(t, unitOf(malformed)), "malformed")
}

// The cardinality budget: units x routes x reasons is checked at start-up.
func TestMountRefusesAUnitOverTheSeriesBudget(t *testing.T) {
	t.Parallel()
	perRoute := len(apix.ShellReasons()) + 2
	fits := withConfig(func(cfg *apix.Config) { cfg.MaxSeries = 2 * perRoute })
	two := unitOf(route("GET", "/v1/a", userPolicy(), echo), route("GET", "/v1/b", userPolicy(), echo))
	if problems := mountProblems(t, two, fits); problems != nil {
		t.Fatalf("a unit exactly at the budget was refused: %v", problems)
	}
	tight := withConfig(func(cfg *apix.Config) { cfg.MaxSeries = 2*perRoute - 1 })
	wantOneProblem(t, mountProblems(t, two, tight), "exceed Config.MaxSeries")

	// The budget is over every mounted unit, not per unit.
	b := newServer(t, fits)
	if err := b.server.Mount(two); err != nil {
		t.Fatal(err)
	}
	third := apix.Unit{Name: "others", Routes: []apix.Route{route("GET", "/v1/c", userPolicy(), echo)}, Reasons: []apix.Reason{reasonNotFound}}
	if err := b.server.Mount(third); err == nil {
		t.Fatal("a second unit was mounted past the shared series budget")
	}
}

// Two routes that name one rate policy share one Redis counter, so they must agree.
func TestMountRefusesTwoLimitsUnderOnePolicyName(t *testing.T) {
	t.Parallel()
	limited := func(maximum int) apix.Policy {
		p := userPolicy()
		p.RateLimit = apix.RateLimit{Name: "things:write", Subject: apix.SubjectUID, Max: maximum, Window: time.Hour, Outage: apix.OutageAllow}
		return p
	}
	agree := unitOf(route("POST", "/v1/a", limited(10), echo), route("POST", "/v1/b", limited(10), echo))
	if problems := mountProblems(t, agree); problems != nil {
		t.Fatalf("two routes sharing one limit were refused: %v", problems)
	}
	differ := unitOf(route("POST", "/v1/a", limited(10), echo), route("POST", "/v1/b", limited(11), echo))
	wantOneProblem(t, mountProblems(t, differ), "share one counter")

	b := newBench(t, unitOf(route("POST", "/v1/a", limited(10), echo)))
	other := apix.Unit{Name: "others", Routes: []apix.Route{route("POST", "/v1/b", limited(11), echo)}, Reasons: []apix.Reason{reasonNotFound}}
	if err := b.server.Mount(other); err == nil {
		t.Fatal("a second unit redeclared a mounted rate policy with another limit")
	}
}

func TestMountRefusesAnInvalidUnitNameAndAnEmptyUnit(t *testing.T) {
	t.Parallel()
	bad := apix.Unit{Name: "Things", Routes: []apix.Route{route("GET", "/v1/a", userPolicy(), echo)}, Reasons: []apix.Reason{reasonNotFound}}
	wantOneProblem(t, mountProblems(t, bad), "unit name")
	wantOneProblem(t, mountProblems(t, apix.Unit{Name: "things", Reasons: []apix.Reason{reasonNotFound}}), "no routes")
}

func TestNewRefusesAnUnsafeConfig(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name string
		edit func(*apix.Config)
	}{
		{"no series budget", func(c *apix.Config) { c.MaxSeries = 0 }},
		{"a short log salt", func(c *apix.Config) { c.LogSalt = []byte("short") }},
		{"a wildcard CORS origin", func(c *apix.Config) { c.CORSAllowedOrigins = []string{"*"} }},
		{"a non-positive timeout", func(c *apix.Config) { c.Timeouts[apix.TimeoutDefault] = 0 }},
		{"a negative drain delay", func(c *apix.Config) { c.DrainDelay = -time.Second }},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			cfg := apix.Config{Timeouts: apix.DefaultTimeouts(), MaxSeries: 100, LogSalt: []byte("0123456789abcdef")}
			log := slog.New(slog.DiscardHandler)
			if _, err := apix.New(cfg, apix.Authenticators{}, &stubGate{}, &stubLimiter{}, prometheus.NewRegistry(), clock.System{}, log); err != nil {
				t.Fatalf("the unedited config is refused: %v", err)
			}
			tc.edit(&cfg)
			if _, err := apix.New(cfg, apix.Authenticators{}, &stubGate{}, &stubLimiter{}, prometheus.NewRegistry(), clock.System{}, log); err == nil {
				t.Fatal("New accepted the config")
			}
		})
	}
}

func TestNewRefusesAMissingDependency(t *testing.T) {
	t.Parallel()
	cfg := apix.Config{Timeouts: apix.DefaultTimeouts(), MaxSeries: 100, LogSalt: []byte("0123456789abcdef")}
	log, reg := slog.New(slog.DiscardHandler), prometheus.NewRegistry()
	if _, err := apix.New(cfg, apix.Authenticators{}, nil, &stubLimiter{}, reg, clock.System{}, log); err == nil {
		t.Error("New accepted a nil gate: every tenant request would be served ungated")
	}
	if _, err := apix.New(cfg, apix.Authenticators{}, &stubGate{}, nil, reg, clock.System{}, log); err == nil {
		t.Error("New accepted a nil limiter")
	}
	if _, err := apix.New(cfg, apix.Authenticators{}, &stubGate{}, &stubLimiter{}, reg, nil, log); err == nil {
		t.Error("New accepted a nil clock")
	}
	if _, err := apix.New(cfg, apix.Authenticators{}, &stubGate{}, &stubLimiter{}, reg, clock.System{}, nil); err == nil {
		t.Error("New accepted a nil logger")
	}
	// One registry holds one set of request metrics.
	if _, err := apix.New(cfg, apix.Authenticators{}, &stubGate{}, &stubLimiter{}, reg, clock.System{}, log); err != nil {
		t.Fatal(err)
	}
	if _, err := apix.New(cfg, apix.Authenticators{}, &stubGate{}, &stubLimiter{}, reg, clock.System{}, log); err == nil {
		t.Error("New registered the request metrics twice on one registry")
	}
}
