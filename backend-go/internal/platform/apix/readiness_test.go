package apix

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
)

func TestReadyRejectsDrainDuringProbe(t *testing.T) {
	t.Parallel()
	s := &Server{}
	if err := s.AddReadiness("dependency", func(context.Context) error {
		s.draining.Store(true)
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	response := httptest.NewRecorder()
	s.ready(response, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/readyz", nil))
	if response.Code != http.StatusServiceUnavailable {
		t.Fatalf("readiness during drain = %d, want 503", response.Code)
	}
}

// The ops mux may bind the pod address (apid --ops-listen=0.0.0.0:PORT for Managed Prometheus),
// so it serves exactly /healthz, /readyz and /metrics: no pprof, expvar, debug or API route.
func TestOpsHandlerServesOnlyProbesAndMetrics(t *testing.T) {
	t.Parallel()
	ops := (&Server{gather: prometheus.NewRegistry()}).OpsHandler()
	for _, c := range []struct {
		method, path string
		want         int
	}{
		{http.MethodGet, "/healthz", 200}, {http.MethodGet, "/readyz", 200}, {http.MethodGet, "/metrics", 200},
		{http.MethodGet, "/", 404}, {http.MethodGet, "/debug/pprof/", 404}, {http.MethodGet, "/debug/pprof/heap", 404},
		{http.MethodGet, "/debug/vars", 404}, {http.MethodGet, "/admin", 404}, {http.MethodGet, "/v1/conversations", 404},
		{http.MethodPost, "/metrics", 405}, {http.MethodPost, "/healthz", 405},
	} {
		response := httptest.NewRecorder()
		ops.ServeHTTP(response, httptest.NewRequestWithContext(t.Context(), c.method, c.path, nil))
		if response.Code != c.want {
			t.Errorf("%s %s = %d, want %d", c.method, c.path, response.Code, c.want)
		}
	}
}
