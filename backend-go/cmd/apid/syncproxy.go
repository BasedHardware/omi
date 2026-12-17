package main

import (
	"log/slog"
	"net/http"
	"net/http/httputil"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Use the direct backend-sync origin from runtime_env.yaml. Sending these
// bytes to the public host would re-enter the same weighted rule.
func syncProxy(mode SelectionMode) *apix.UploadProxy {
	if mode != ModeRoutes {
		return nil
	}
	return &apix.UploadProxy{Candidate: ordinaryCandidate, Handler: &httputil.ReverseProxy{
		Rewrite: func(p *httputil.ProxyRequest) {
			p.Out.URL.Scheme = "https"
			p.Out.URL.Host = "backend-sync-hhibjajaja-uc.a.run.app"
			p.Out.Host = p.Out.URL.Host
			p.Out.URL.Path = "/v2/sync-local-files"
			p.Out.URL.RawPath = ""
			p.Out.URL.RawQuery = p.In.URL.RawQuery
			p.Out.Header.Del("X-Serverless-Authorization")
		},
		ErrorLog:     slog.NewLogLogger(slog.DiscardHandler, slog.LevelError),
		ErrorHandler: func(w http.ResponseWriter, _ *http.Request, _ error) { w.WriteHeader(http.StatusServiceUnavailable) },
	}}
}

// Excluded requests stream directly to Python, including unknown-length
// requests and batches outside Go's processing budget. Python enforces its
// 200 MiB per-part contract without a Go whole-request rejection.
func ordinaryCandidate(r *http.Request) bool {
	if r.URL.RawQuery != "" || r.ContentLength <= 0 || r.ContentLength > 64<<20 ||
		len(r.Header.Values("Content-Type")) != 1 || r.Header.Get("Content-Encoding") != "" {
		return false
	}
	for key := range r.Header {
		k := strings.ToLower(key)
		if strings.HasPrefix(k, "x-byok-") || strings.HasPrefix(k, "x-omi-") {
			return false
		}
	}
	return true
}
