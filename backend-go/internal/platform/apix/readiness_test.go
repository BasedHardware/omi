package apix

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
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
