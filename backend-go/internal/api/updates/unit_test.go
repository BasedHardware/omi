package updates_test

import (
	"context"
	"crypto/sha256"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestEveryRouteIsDeclaredOnceWithAFullPolicy(t *testing.T) {
	unit := (&world{}).unit(t)
	apitest.CheckPolicies(t, unit)
	if unit.Name != "updates" {
		t.Errorf("unit name %q", unit.Name)
	}
	want := map[string]apix.AuthClass{
		"GET /v2/firmware/latest":                      apix.AuthNone,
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
		"POST /v2/desktop/releases":                    apix.AuthAdminKey,
		"GET /v2/desktop/releases/{release_id}":        apix.AuthAdminKey,
		"POST /v2/desktop/channels/promote":            apix.AuthAdminKey,
		"POST /v2/desktop/previews/publish":            apix.AuthSignedToken,
		"DELETE /v2/desktop/previews/{slug}":           apix.AuthSignedToken,
		"POST /v2/desktop/beta/candidates/reserve":     apix.AuthSignedToken,
		"POST /v2/desktop/beta/promote-candidate":      apix.AuthSignedToken,
		"PUT /v2/desktop/beta/admission":               apix.AuthAdminKey,
		"POST /v2/desktop/beta/breakglass":             apix.AuthAdminKey,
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

		acceptsBody := route.Method != http.MethodGet && route.Pattern != "/v2/desktop/clear-cache"
		if (p.MaxBodyBytes > 0) != acceptsBody {
			t.Errorf("%s: MaxBodyBytes = %d", key, p.MaxBodyBytes)
		}
		if route.Handle == nil || p.Deletion != apix.GateNone || p.RateLimit != apix.NoRateLimit() || p.Timeout != apix.TimeoutDefault ||
			p.Surface == "" || p.DataDomain == "" || p.Deprecated {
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
			if route.Policy.OptionalFirebaseAudience || len(route.Policy.Headers) != 0 {
				t.Errorf("%s reads headers %v", route.Pattern, route.Policy.Headers)
			}
			continue
		}
		auth := route.Policy.Auth
		if len(auth) != 1 || auth[0] != apix.AuthNone || !route.Policy.OptionalFirebaseAudience {
			t.Errorf("auth = %v, optional Firebase audience = %t", auth, route.Policy.OptionalFirebaseAudience)
		}
		if len(route.Policy.Headers) != 1 || route.Policy.Headers[0] != "X-Omi-App-Channel" {
			t.Errorf("headers = %v", route.Policy.Headers)
		}
	}
}

type firmwareAudienceVerifier struct {
	status int
	calls  int
}

func (v *firmwareAudienceVerifier) Authenticate(context.Context, apix.AuthClass, apix.Input) (apix.Principal, *apix.Error) {
	v.calls++
	if v.status != 0 {
		return apix.Principal{}, &apix.Error{Status: v.status}
	}
	return apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "uid-test-firmware"}, nil
}

func TestFirmwareLatestMountsAndVerifiesOnlyWhenTheReleaseNeedsAnAudience(t *testing.T) {
	for _, tc := range []struct {
		name, credential string
		restricted       bool
		verifierStatus   int
		wantStatus       int
		wantCalls        int
	}{
		{name: "anonymous", restricted: true, wantStatus: http.StatusNotFound},
		{name: "verified", credential: "Bearer test", restricted: true, wantStatus: http.StatusOK, wantCalls: 1},
		{name: "invalid", credential: "Bearer test", restricted: true, verifierStatus: http.StatusUnauthorized, wantStatus: http.StatusNotFound, wantCalls: 1},
		{name: "outage", credential: "Bearer test", restricted: true, verifierStatus: http.StatusServiceUnavailable, wantStatus: http.StatusNotFound, wantCalls: 1},
		{name: "public release", credential: "Bearer test", wantStatus: http.StatusOK},
	} {
		t.Run(tc.name, func(t *testing.T) {
			body := "<!-- KEY_VALUE_START\nrelease_firmware_version: 3.0.19\nKEY_VALUE_END -->"
			if tc.restricted {
				body = fmt.Sprintf("<!-- KEY_VALUE_START\nrelease_firmware_version: 3.0.19\nallow_uid_sha256: %x\nrollout_percent: 0\nKEY_VALUE_END -->",
					sha256.Sum256([]byte("uid-test-firmware")))
			}
			w := &world{lists: feedLists(updates.FeedFirmware, []rules.Release{{
				Tag: "Omi_CV1_v3.0.19", Body: body, PublishedAt: "2026-11-21T00:00:00Z",
				Assets: []rules.Asset{{Name: "omi-ota.zip", URL: "https://example.invalid/firmware.zip"}},
			}})}
			verifier := &firmwareAudienceVerifier{status: tc.verifierStatus}
			auth := make(apix.Authenticators)
			auth[apix.AuthFirebaseUser] = verifier
			kit := apitest.Open(t, w.unit(t), apitest.Deps{
				Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{},
				Auth: auth,
			})
			req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v2/firmware/latest?device_model=Omi+CV+1&firmware_revision=3.0.0&hardware_revision=rev&manufacturer_name=Omi", nil)
			req.Header.Set("Authorization", tc.credential)
			res := httptest.NewRecorder()
			kit.Handler().ServeHTTP(res, req)
			if res.Code != tc.wantStatus || verifier.calls != tc.wantCalls {
				t.Errorf("status = %d, verifier calls = %d, want %d and %d", res.Code, verifier.calls, tc.wantStatus, tc.wantCalls)
			}
		})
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
	if len(seen) != 18 {
		t.Errorf("%d reasons, want 18: a new reason needs a row in the README", len(seen))
	}
	if len(updates.Feeds()) != 2 || len(updates.PointerModes()) != 2 {
		t.Error("the Feed and PointerMode sets changed")
	}
}

func TestTheUnitDoesNotBuildWithoutEveryPortAndAMode(t *testing.T) {
	w := &world{}
	full := updates.Ports{
		Registry: w, Beta: w, Evidence: w, Releases: w, Pointers: w, Previews: w, Policies: w, Notices: w.notices(), Clock: clock.Fixed{T: now},
		Mode: updates.PointersPrimary,
	}
	if _, err := updates.Unit(full); err != nil {
		t.Fatal(err)
	}
	for name, strip := range map[string]func(*updates.Ports){
		"registry": func(p *updates.Ports) { p.Registry = nil },
		"beta":     func(p *updates.Ports) { p.Beta = nil },
		"evidence": func(p *updates.Ports) { p.Evidence = nil },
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
