package updates_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestEveryRouteIsDeclaredOnceWithAFullPolicy(t *testing.T) {
	unit := (&world{}).unit(t)
	if unit.Name != "updates" {
		t.Errorf("unit name %q", unit.Name)
	}
	want := map[string]apix.AuthClass{
		"GET /v2/firmware/latest":                      apix.AuthFirebaseUser,
		"GET /v2/firmware/stable":                      apix.AuthNone,
		"GET /v2/firmware/version":                     apix.AuthNone,
		"GET /v2/desktop/appcast.xml":                  apix.AuthNone,
		"GET /v2/desktop/download/latest":              apix.AuthNone,
		"GET /v2/desktop/download/beta":                apix.AuthNone,
		"GET /v2/desktop/update-feed/windows":          apix.AuthNone,
		"GET /v2/desktop/download/windows":             apix.AuthNone,
		"GET /v2/desktop/previews/{slug}":              apix.AuthNone,
		"GET /v2/desktop/previews/{slug}/{source_sha}": apix.AuthNone,
		"GET /v2/desktop/update-policy":                apix.AuthNone,
		"POST /v2/desktop/clear-cache":                 apix.AuthAdminKey,
	}
	seen := map[string]bool{}
	for _, route := range unit.Routes {
		key := route.Method + " " + route.Pattern
		if seen[key] {
			t.Errorf("%s is declared twice", key)
		}
		seen[key] = true
		first, known := want[key]
		p := route.Policy
		if !known || len(p.Auth) == 0 || p.Auth[0] != first {
			t.Errorf("%s: auth %v, want first %q (known %v)", key, p.Auth, first, known)
		}
		if route.Handle == nil || p.Deletion != apix.GateNone || p.RateLimit != apix.NoRateLimit() || p.Timeout != apix.TimeoutDefault ||
			p.MaxBodyBytes != apix.BodyNone || p.Surface == "" || p.DataDomain == "" || p.Deprecated {
			t.Errorf("%s: policy %+v", key, p)
		}
	}
	if len(seen) != len(want) {
		t.Errorf("%d routes declared, want %d", len(seen), len(want))
	}
}

func TestTheNewestFirmwareCheckAcceptsAnAccountOrNoneAndReadsOnlyTheChannelHeader(t *testing.T) {
	for _, route := range (&world{}).unit(t).Routes {
		if route.Pattern != "/v2/firmware/latest" {
			if len(route.Policy.Headers) != 0 {
				t.Errorf("%s reads headers %v", route.Pattern, route.Policy.Headers)
			}
			continue
		}
		auth := route.Policy.Auth
		if len(auth) != 2 || auth[0] != apix.AuthFirebaseUser || auth[1] != apix.AuthNone {
			t.Errorf("auth = %v; an unverified caller must stay anonymous, not be refused", auth)
		}
		if len(route.Policy.Headers) != 1 || route.Policy.Headers[0] != "X-Omi-App-Channel" {
			t.Errorf("headers = %v", route.Policy.Headers)
		}
	}
}

func TestReasonsAreDeclaredOnceAndNeverReuseAShellReason(t *testing.T) {
	shell := make(map[apix.Reason]bool)
	for _, reason := range apix.ShellReasons() {
		shell[reason] = true
	}
	seen := make(map[apix.Reason]bool)
	for _, reason := range updates.Reasons() {
		if seen[reason] || shell[reason] || reason == "" {
			t.Errorf("reason %q is repeated, empty or the shell's", reason)
		}
		seen[reason] = true
	}
	if len(seen) != 15 {
		t.Errorf("%d reasons, want 15: a new reason needs a row in the README", len(seen))
	}
	if len(updates.Feeds()) != 2 || len(updates.PointerModes()) != 2 {
		t.Error("the Feed and PointerMode sets changed")
	}
}

func TestTheUnitDoesNotBuildWithoutEveryPortAndAMode(t *testing.T) {
	w := &world{}
	full := updates.Ports{
		Releases: w, Pointers: w, Previews: w, Policies: w, Notices: w.notices(), Clock: clock.Fixed{T: now},
		Mode: updates.PointersPrimary,
	}
	if _, err := updates.Unit(full); err != nil {
		t.Fatal(err)
	}
	for name, strip := range map[string]func(*updates.Ports){
		"releases": func(p *updates.Ports) { p.Releases = nil },
		"pointers": func(p *updates.Ports) { p.Pointers = nil },
		"previews": func(p *updates.Ports) { p.Previews = nil },
		"policies": func(p *updates.Ports) { p.Policies = nil },
		"notices":  func(p *updates.Ports) { p.Notices = nil },
		"clock":    func(p *updates.Ports) { p.Clock = nil },
		"mode":     func(p *updates.Ports) { p.Mode = 0 },
	} {
		ports := full
		strip(&ports)
		if _, err := updates.Unit(ports); err == nil {
			t.Errorf("the unit built without %s", name)
		}
	}
}
