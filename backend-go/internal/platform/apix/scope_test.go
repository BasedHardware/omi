package apix_test

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type scopeKey struct{}

func TestRequestScopeWrapsAdmissionAndHandler(t *testing.T) {
	t.Parallel()
	const route0 = "GET /things/{id}"
	var status, hooks atomic.Int32
	scope := func(ctx context.Context, method, pattern string) (context.Context, func(int)) {
		return context.WithValue(ctx, scopeKey{}, method+" "+pattern), func(s int) { status.Store(int32(s)) }
	}
	hook := func(ctx context.Context, _ apix.Activity) {
		if ctx.Value(scopeKey{}) != route0 {
			t.Error("activity hook outside the request scope")
		}
		hooks.Add(1)
	}
	b := newServer(t, withActivity(hook), withConfig(func(c *apix.Config) { c.RequestScope = scope }))
	p := userPolicy()
	p.Effect, p.AuthActivity = apix.EffectPureRead, apix.AuthWithActivityHooks
	handle := func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		if ctx.Value(scopeKey{}) != route0 {
			t.Error("handler outside the request scope")
		}
		if in.Path("id") == "fail" {
			return apix.Output{}, errors.New("store failed")
		}
		return echo(ctx, c, in)
	}
	if err := b.server.Mount(unitOf(route("GET", "/things/{id}", p, handle))); err != nil {
		t.Fatal(err)
	}
	for path, want := range map[string]int{"/things/7": http.StatusOK, "/things/fail": http.StatusInternalServerError} {
		if got := b.do(t, request{method: "GET", path: path, uid: testUID}); got.Code != want || status.Load() != int32(want) {
			t.Fatalf("%s: answered %d, scope saw %d, want %d", path, got.Code, status.Load(), want)
		}
	}
	// A refusal before the handler still ends the scope with its status.
	if got := b.do(t, request{method: "GET", path: "/things/7"}); got.Code != http.StatusUnauthorized || status.Load() != http.StatusUnauthorized {
		t.Fatalf("refusal: answered %d, scope saw %d", got.Code, status.Load())
	}
	if hooks.Load() != 2 {
		t.Fatalf("hook ran %d times", hooks.Load())
	}
}

func TestMetricsHandlerServesOnlyMetrics(t *testing.T) {
	t.Parallel()
	h := newServer(t).server.MetricsHandler()
	for path, want := range map[string]int{"/metrics": http.StatusOK, "/readyz": http.StatusNotFound, "/healthz": http.StatusNotFound} {
		w := httptest.NewRecorder()
		h.ServeHTTP(w, httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, http.NoBody))
		if w.Code != want {
			t.Errorf("%s: %d, want %d", path, w.Code, want)
		}
	}
}
