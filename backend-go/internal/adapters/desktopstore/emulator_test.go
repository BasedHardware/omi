package desktopstore_test

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/desktopstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/desktop"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const deletingUID = "uid-test-deleting-desktop"

func TestPublicRoutesWithRedisAndFirestoreFences(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	probe := newProbe(t, redistest.Open(t, os.Getenv))
	bench.Mark(t, deletingUID, map[string]any{"wipe_status": "in_progress"})
	gate := &emulatorGate{store: bench.Store}
	probe := newProbe(t, redistest.Open(t, os.Getenv))
	t.Cleanup(func() {
		if reads := gate.reads.Load(); reads != 1 {
			t.Errorf("deletion marker reads = %d, want just the tenant control's read", reads)
		}
	})
	unit, err := desktop.New(desktop.Config{}, probe, func(string) bool { return false })
	if err != nil {
		t.Fatal(err)
	}
	kit := apitest.Open(t, unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}})
	checkDeletingTenant(t, kit)
	handler := kit.Handler()
	for _, tc := range []struct {
		method, path string
		status       int
		body         string
	}{
		{"GET", "/", 200, `{"backend_release_sha":null,"chat_contract_version":"1","runtime_implementation":"go","service":"omi-desktop-backend","status":"healthy","version":"0.1.0"}`},
		{"GET", "/health", 200, `{"backend_release_sha":null,"chat_contract_version":"1","runtime_implementation":"go","service":"omi-desktop-backend","status":"healthy","version":"0.1.0"}`},
		{"GET", "/ready", 200, `{"status":"ready","service":"omi-desktop-backend","redis":{"status":"ready"}}`},
		{"GET", "/.well-known/apple-developer-domain-association.txt", 200, ""},
		{"POST", "/v2/agent/provision", 410, `{"detail":"The cloud Agent VM has been retired and can no longer be provisioned."}`},
		{"POST", "/v2/agent/vm/stop-self", 410, `{"detail":"The cloud Agent VM has been retired and can no longer be provisioned."}`},
		{"GET", "/v2/agent/status", 200, "null"},
	} {
		t.Run(tc.method+" "+tc.path, func(t *testing.T) {
			t.Parallel()
			got := serve(t, handler, tc.method, tc.path)
			if got.Code != tc.status || got.Body.String() != tc.body {
				t.Errorf("got %d %s, want %d %s", got.Code, got.Body, tc.status, tc.body)
			}
		})
	}
}

type emulatorGate struct {
	store *docstore.Store
	reads atomic.Int64
}

func (g *emulatorGate) Status(ctx context.Context, uid string) (apix.Marker, error) {
	g.reads.Add(1)
	fields, err := g.store.ReadDeletionMarker(ctx, uid)
	return apix.Marker{Exists: fields != nil, Status: fields["wipe_status"]}, err
}

func checkDeletingTenant(t *testing.T, kit *apitest.Kit) {
	t.Helper()
	control := apix.Unit{Name: "desktop-test-control", Reasons: []apix.Reason{"unexpected_control"}, Routes: []apix.Route{{
		Method: "GET", Pattern: "/test/deleting-tenant",
		Policy: apix.Policy{
			Auth: []apix.AuthClass{apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
			RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
			Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainApps,
		},
		Handle: apix.Typed(func(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil },
			func(context.Context, apix.Call, struct{}) (struct{}, error) {
				return struct{}{}, &apix.Error{Status: http.StatusInternalServerError, Reason: "unexpected_control"}
			}, func(struct{}) apix.Output { return apix.Output{} }),
	}}}
	if err := kit.Server.Mount(control); err != nil {
		t.Fatal(err)
	}
	got := serve(t, kit.Handler(), "GET", "/test/deleting-tenant")
	if got.Code != http.StatusForbidden {
		t.Fatalf("the tenant control got %d %s, want the deletion gate's 403", got.Code, got.Body)
	}
}

func TestReadySanitizesRedisAuthenticationFailure(t *testing.T) {
	t.Parallel()
	cfg := redistest.Config(t, os.Getenv)
	cfg.Password = "wrong-redis-test-password"
	redis, err := redisx.New(cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := redis.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	unit, err := desktop.New(desktop.Config{}, newProbe(t, redis), func(string) bool { return false })
	if err != nil {
		t.Fatal(err)
	}
	kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	got := serve(t, kit.Handler(), "GET", "/ready")
	const want = `{"status":"not_ready","service":"omi-desktop-backend","redis":{"status":"unavailable","failure_class":"auth_config"}}`
	if got.Code != http.StatusServiceUnavailable || got.Body.String() != want {
		t.Errorf("got %d %s, want 503 %s", got.Code, got.Body, want)
	}
}

func newProbe(t *testing.T, redis *redisx.Client) *desktopstore.RedisReadiness {
	t.Helper()
	probe, err := desktopstore.NewRedisReadiness(redis)
	if err != nil {
		t.Fatal(err)
	}
	return probe
}

func serve(t *testing.T, handler http.Handler, method, path string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, path, nil)
	req.Header.Set("Authorization", apitest.Bearer(deletingUID))
	req.Header.Set("X-Byok-Anthropic", "synthetic-unenrolled-key")
	got := httptest.NewRecorder()
	handler.ServeHTTP(got, req)
	return got
}
