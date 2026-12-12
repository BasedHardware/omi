package main

import (
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestProbeRoutesDuringDrain(t *testing.T) {
	t.Parallel()
	s, registry, err := newServer(config{}, make(chan struct{}))
	if err != nil {
		t.Fatal(err)
	}
	handler := s.routes(registry)
	check := func(path string, want int) {
		t.Helper()
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil))
		if rec.Code != want {
			t.Errorf("GET %s = %d, want %d", path, rec.Code, want)
		}
	}
	check("/healthz", http.StatusOK)
	check("/readyz", http.StatusOK)
	check("/livez", http.StatusOK)
	check("/metrics", http.StatusOK)
	s.startDrain()
	check("/healthz", http.StatusServiceUnavailable)
	check("/readyz", http.StatusServiceUnavailable)
	check("/livez", http.StatusOK)
}
