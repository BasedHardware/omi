//go:build !apidfixture

package main

import (
	"net/http"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
)

// defaultAuth is the production key source: Google's published Firebase keys over
// the default transport. It reads no fixture configuration.
func defaultAuth(_, _ string, _ *githubreleases.Config) (http.RoundTripper, bool, error) {
	return http.DefaultTransport, false, nil
}
