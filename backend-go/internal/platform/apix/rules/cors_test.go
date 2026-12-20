package rules_test

import (
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// Reproduces Starlette's CORSMiddleware as backend/main.py:142-163 configures it. The
// recorder reads the keyword arguments out of main.py, so a changed exposed-header list
// shows up here.
func TestCORSMatchesStarletteForEveryRecordedCase(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	for _, tc := range v.CORS.Cases {
		t.Run(tc.Name, func(t *testing.T) {
			t.Parallel()
			decision := rules.CORS(rules.CORSFacts{
				Options: tc.Method == http.MethodOptions, Origin: tc.Headers["origin"],
				RequestMethod:  tc.Headers["access-control-request-method"],
				RequestHeaders: tc.Headers["access-control-request-headers"],
				Allowed:        v.CORS.Allowed,
			})
			got := map[string]string{}
			for name, value := range decision.Header {
				got[strings.ToLower(name)] = value
			}
			if !sameJSON(t, got, tc.CORS) {
				t.Fatal("the CORS headers differ from Starlette's")
			}
			preflight := tc.Method == http.MethodOptions && tc.Headers["access-control-request-method"] != ""
			if decision.Preflight != preflight {
				t.Fatalf("preflight = %v", decision.Preflight)
			}
			if preflight && (decision.Status != tc.Status || decision.Body != tc.Body) {
				t.Fatalf("preflight answered %d %q, Starlette %d %q", decision.Status, decision.Body, tc.Status, tc.Body)
			}
		})
	}
}

func TestValidOriginsRefusesAWildcard(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name    string
		origins []string
		valid   bool
	}{
		{"no origins is valid: nothing is allowed", nil, true},
		{"exact origins are valid", []string{"https://app.example.test", "https://admin.example.test"}, true},
		{"a wildcard is refused", []string{"https://app.example.test", "*"}, false},
		{"an empty entry is refused", []string{""}, false},
		{"an entry with surrounding space is refused", []string{" https://app.example.test"}, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := rules.ValidOrigins(tc.origins); got != tc.valid {
				t.Fatalf("got %v", got)
			}
		})
	}
}
