//go:build !apidfixture

package main

import (
	"errors"
	"net/http"
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth/jwksfixture"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
)

// fixtureAuth is the copy of fixture.go's hook for untagged test builds.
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
