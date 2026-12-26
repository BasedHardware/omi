package synchttp

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestHeldStageUnavailable(t *testing.T) {
	page := func(context.Context, apix.Call, int, float64, string) ([]HeldJob, error) {
		t.Fatal("invalid stage reached the store")
		return nil, nil
	}
	for _, stage := range []string{"", "local", "offline", "unknown"} {
		reads := 0
		u := HeldManifest(stage, page, nil)
		kit := apitest.Open(t, u, apitest.Deps{Gate: markerReads{reads: &reads}, Limiter: apitest.Unlimited{}})
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, HeldPath, nil)
		req.Header.Set("Authorization", apitest.Bearer("held-owner"))
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, req)
		if w.Code != 503 || w.Body.String() != `{"detail":"held_replay_stage_unavailable"}` {
			t.Fatalf("%q %d %s", stage, w.Code, w.Body.String())
		}
	}
}

func TestHeldCursor(t *testing.T) {
	for val, want := range map[float64]string{0: "0.0", 1e-5: "1e-05", 1e-4: "0.0001", 1e15: "1000000000000000.0", 1e16: "1e+16", 1700000000.25: "1700000000.25"} {
		if s := heldTimestamp(val); s != want {
			t.Errorf("cursor %s, want %s", s, want)
		}
		if n, id, ok := heldCursor(want + ":a:b"); !ok || n != val || id != "a:b" {
			t.Errorf("could not resume %s", want)
		}
	}
}
