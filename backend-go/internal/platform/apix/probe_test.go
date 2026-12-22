package apix

import (
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestProbeNeedsDirectSuccess(t *testing.T) {
	for _, code := range []int{200, 302, 503} {
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path != "/readyz" {
				t.Errorf("unexpected path %q", r.URL.Path)
			}
			w.Header().Set("Location", "/healthz")
			w.WriteHeader(code)
		}))
		t.Cleanup(server.Close)
		addr := server.Listener.Addr().String()
		if err := Probe(t.Context(), addr, []string{"/readyz"}); (err == nil) != (code == 200) {
			t.Errorf("status %d: %v", code, err)
		}
		if Probe(t.Context(), addr, []string{"/metrics"}) == nil {
			t.Fatal("accepted a non-probe path")
		}
	}
}
