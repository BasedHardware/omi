//go:build apidfixture

package main

import (
	"errors"
	"net/http"
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth/jwksfixture"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
)

// The apidfixture build (local parity runs and the binary boot test) is the only
// apid binary that verifies tokens against a fixture key set. The production build
// compiles auth.go instead and never reads APID_FIREBASE_JWKS_FILE.
var defaultAuth = fixtureAuth

// fixtureAuth serves APID_FIREBASE_JWKS_FILE to the Firebase verifier, only beside
// a loopback demo emulator. Keep it identical to the copy in fixture_test.go.
func fixtureAuth(project, emulator string, github *githubreleases.Config) (http.RoundTripper, bool, error) {
	path := os.Getenv(jwksfixture.Env)
	if path == "" {
		return http.DefaultTransport, false, nil
	}
	if !demoProject.MatchString(project) || !loopback(emulator, false) {
		return nil, false, errors.New(jwksfixture.Env + " requires a loopback demo emulator")
	}
	keys, err := jwksfixture.Load(path)
	if err != nil {
		return nil, false, err
	}
	github.Base = "http://127.0.0.1:1" // keep GitHub release reads offline
	return keys, true, nil
}
