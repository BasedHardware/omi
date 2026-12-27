package apix_test

import (
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Reproduces Starlette's CORSMiddleware as backend/main.py:138-166 configures it, through
// the shell, for every recorded case: simple requests, preflights from allowed and other
// origins, and an OPTIONS that is not a preflight.
func TestCORSMatchesStarletteThroughTheShell(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	b := newBench(t, unitOf(route("GET", "/thing", publicPolicy(), echo)),
		withConfig(func(c *apix.Config) { c.CORSAllowedOrigins = v.CORS.Allowed }))
	preflights, refused := 0, 0
	for _, tc := range v.CORS.Cases {
		got := b.do(t, request{method: tc.Method, path: "/thing", headers: tc.Headers})
		if got.Code != tc.Status {
			t.Errorf("%s: Go %d, Python %d", tc.Name, got.Code, tc.Status)
			continue
		}
		for name, values := range got.Header() {
			lower := strings.ToLower(name)
			if !strings.HasPrefix(lower, "access-control-") && lower != "vary" {
				continue
			}
			if want, sent := tc.CORS[lower]; !sent || want != values[0] {
				t.Errorf("%s: Go sends %s: %q, Python %q (sent=%v)", tc.Name, name, values[0], want, sent)
			}
		}
		for name, want := range tc.CORS {
			if got.Header().Get(name) != want {
				t.Errorf("%s: %s = %q, Python %q", tc.Name, name, got.Header().Get(name), want)
			}
		}
		if tc.Method != http.MethodOptions || tc.Headers["access-control-request-method"] == "" {
			continue
		}
		preflights++
		if got.Body.String() != tc.Body {
			t.Errorf("%s: body %q, Python %q", tc.Name, got.Body, tc.Body)
		}
		if tc.Status != http.StatusOK {
			refused++
		}
	}
	if preflights == 0 || refused == 0 {
		t.Fatal("the vectors lost their preflight cases")
	}
	// A preflight never reaches a route, so it is counted as unmatched, with its own reasons.
	if n := b.requests(t, "none", "unmatched", "OPTIONS", "4xx", apix.ReasonCORSRefused); n != float64(refused) {
		t.Fatalf("cors_refused counted %v times, want %d", n, refused)
	}
	if n := b.requests(t, "none", "unmatched", "OPTIONS", "2xx", apix.ReasonOK); n != float64(preflights-refused) {
		t.Fatalf("allowed preflights counted %v times, want %d", n, preflights-refused)
	}
}

// With no configured origin the shell sends no CORS header at all.
func TestNoConfiguredOriginAllowsNoBrowserOrigin(t *testing.T) {
	t.Parallel()
	b := newBench(t, unitOf(route("GET", "/thing", publicPolicy(), echo)))
	got := b.do(t, request{method: "GET", path: "/thing", headers: map[string]string{"Origin": "https://app.example.test"}})
	if got.Code != http.StatusOK || got.Header().Get("Access-Control-Allow-Origin") != "" {
		t.Fatalf("got %d with Access-Control-Allow-Origin %q", got.Code, got.Header().Get("Access-Control-Allow-Origin"))
	}
}
