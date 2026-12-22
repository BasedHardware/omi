// Package apitest is the test kit for a unit built on apix: a Call for a port's own tests,
// the unit mounted on a real apix.Server with test authenticators, and the checks every
// unit runs (policy against the manifest, logs, series budget, departures).
package apitest

import (
	"bytes"
	"context"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// The kit's fixed credentials. None is a secret: they exist only in tests and in the
// parity harness, whose Python side is configured with the same admin key.
const (
	// TestAdminKey is the admin key the kit's authenticators accept when Deps.AdminKey is
	// empty. A request authenticates as a user with "Authorization: Bearer <key><uid>", the
	// form the Python app accepts (backend/utils/other/endpoints.py:170-188), so one parity
	// case drives both runtimes.
	TestAdminKey = "apitest-admin-key-0123456789abcdef"
	// TestOIDCIdentity is the bearer value the kit's internal-OIDC authenticator accepts.
	TestOIDCIdentity = "apitest-oidc-token"
	// TestOIDCAudience and TestOIDCInvoker are that authenticator's configuration.
	TestOIDCAudience = "https://apitest.invalid/internal"
	TestOIDCInvoker  = "apitest-invoker@apitest.invalid"
)

// Deps is what a unit under test is mounted with.
type Deps struct {
	UploadProxy    *apix.UploadProxy
	DetailFallback http.Handler
	// Gate and Limiter are required. OpenGate and Unlimited are the explicit stand-ins for
	// a unit that touches neither Firestore nor Redis.
	Gate    apix.Gate
	Limiter apix.Limiter
	// ActivityHook must be supplied explicitly for units with activity on admission.
	ActivityHook apix.ActivityHook
	// RecordsActivity names the read-only routes that run ActivityHook (apix.Config).
	RecordsActivity func(method, pattern string) bool
	// Auth adds or replaces authenticators, for a unit with its own mechanism (Developer
	// API keys, MCP, support).
	Auth apix.Authenticators
	// Fences are mounted and run by the shell in the given order.
	Fences []apix.Fence
	// AdminKey replaces TestAdminKey.
	AdminKey string
	// Clock is the shell's clock; nil means the wall clock.
	Clock clock.Clock
	// Log receives the shell's JSON log lines; nil discards them.
	Log io.Writer
	// Timeouts replaces apix.DefaultTimeouts.
	Timeouts map[apix.TimeoutClass]time.Duration
	// MaxSeries replaces the kit's generous series budget, for a test of the budget itself.
	MaxSeries int
}

// OpenGate is a Gate for a unit that keeps no tenant data: no account is being deleted.
// A unit that writes tenant data is tested with internal/adapters/apigate on the emulator.
type OpenGate struct{}

// Status reports no marker.
func (OpenGate) Status(context.Context, string) (apix.Marker, error) { return apix.Marker{}, nil }

// IgnoreActivity stands in for activity recording in handler tests.
func IgnoreActivity(context.Context, apix.Activity) {}

// Unlimited is a Limiter for a unit whose test is not about rate limits: every request is
// the first of its window. A unit's limit is tested with internal/adapters/apiratelimit.
type Unlimited struct{}

// Take reports the first request of a window.
func (Unlimited) Take(_ context.Context, limit apix.RateLimit, _ string) (apix.Count, error) {
	return apix.Count{Current: 1, TTLSeconds: int64(limit.Window / time.Second), Max: int64(limit.Max)}, nil
}

// Bearer returns the Authorization header value that authenticates a test request as uid.
func Bearer(uid string) string { return "Bearer " + TestAdminKey + uid }

// CallForTest returns a live Call for tenant with optional validated provider names.
func CallForTest(tb testing.TB, tenant string, keys ...string) apix.Call {
	tb.Helper()
	return apixtest.NewCall(tb.Context(), tb, apixtest.Spec{
		Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: tenant, Keys: slices.Clone(keys)},
		Unit:      "apitest", Method: http.MethodPost, Pattern: "/apitest",
	})
}

// Kit is one unit mounted on a real apix.Server.
type Kit struct {
	// Server is the shell the unit is mounted on.
	Server *apix.Server
	// Registry holds the shell's metrics.
	Registry *prometheus.Registry
	watch    *watcher
}

// Handler is the API handler. Once a log line has carried an authenticated uid, it answers
// every request with 500, so a parity run cannot pass over a leak.
func (k *Kit) Handler() http.Handler {
	api := k.Server.Handler()
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if k.watch.leaked.Load() {
			http.Error(w, "apitest: a log line contains an authenticated test uid", http.StatusInternalServerError)
			return
		}
		api.ServeHTTP(w, r)
	})
}

// Logs returns everything the shell has logged.
func (k *Kit) Logs() []byte { return k.watch.bytes() }

// LeakedUID reports whether a log line carried a uid the kit authenticated.
func (k *Kit) LeakedUID() bool { return k.watch.leaked.Load() }

// Mount mounts one unit on a real apix.Server with the kit's authenticators.
func Mount(unit apix.Unit, deps Deps) (*Kit, error) {
	if deps.Gate == nil || deps.Limiter == nil {
		return nil, errors.New("apitest: Deps.Gate and Deps.Limiter are required (OpenGate, Unlimited)")
	}
	key := deps.AdminKey
	if key == "" {
		key = TestAdminKey
	}
	admin, err := apix.NewAdminKey(key, true)
	if err != nil {
		return nil, err
	}
	oidc, err := apix.NewInternalOIDC(apix.OIDCConfig{Audience: TestOIDCAudience, Invoker: TestOIDCInvoker},
		func(_ context.Context, token, _ string) (*idtoken.Payload, error) {
			if token != TestOIDCIdentity {
				return nil, errors.New("apitest: not the test token")
			}
			return &idtoken.Payload{Claims: map[string]any{"email": TestOIDCInvoker, "email_verified": true}}, nil
		})
	if err != nil {
		return nil, err
	}
	watch := &watcher{out: deps.Log}
	auth := make(apix.Authenticators)
	// A test cannot mint a Firebase token, so the user class accepts the admin form too:
	// the same request then authenticates on both runtimes.
	auth[apix.AuthFirebaseUser] = recording{inner: as{admin, apix.AuthAdminKeyUID}, watch: watch}
	auth[apix.AuthAdminKeyUID] = recording{inner: admin, watch: watch}
	auth[apix.AuthAdminKey] = admin
	auth[apix.AuthInternalOIDC] = oidc
	for class, authenticator := range deps.Auth {
		auth[class] = recording{inner: authenticator, watch: watch}
	}
	cfg := apix.Config{UploadProxy: deps.UploadProxy, DetailFallback: deps.DetailFallback,
		ActivityHook: deps.ActivityHook, RecordsActivity: deps.RecordsActivity,
		Timeouts: deps.Timeouts, MaxSeries: deps.MaxSeries, Fences: deps.Fences,
		LogSalt: []byte("apitest-log-salt-0123456789abcdef"),
	}
	if cfg.Timeouts == nil {
		cfg.Timeouts = apix.DefaultTimeouts()
	}
	if cfg.MaxSeries == 0 {
		cfg.MaxSeries = 1 << 20
	}
	var c clock.Clock = clock.System{}
	if deps.Clock != nil {
		c = deps.Clock
	}
	registry := prometheus.NewRegistry()
	server, err := apix.New(cfg, auth, deps.Gate, deps.Limiter, registry, c, slog.New(slog.NewJSONHandler(watch, nil)))
	if err != nil {
		return nil, err
	}
	if err := server.Mount(unit); err != nil {
		return nil, err
	}
	return &Kit{Server: server, Registry: registry, watch: watch}, nil
}

// Handler mounts one unit on a real apix.Server with test authenticators and returns the
// API handler. It is what a unit's cmd/parityd/unit_<id>.go serves. A unit that does not
// mount yields a handler that answers every request with 500 and the refusal, so a run
// cannot pass by serving nothing.
func Handler(unit apix.Unit, deps Deps) http.Handler {
	kit, err := Mount(unit, deps)
	if err != nil {
		message := "apitest: " + err.Error()
		return http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
			http.Error(w, message, http.StatusInternalServerError)
		})
	}
	return kit.Handler()
}

// Open mounts a unit for a Go test. It fails the test if the unit does not mount, and at
// the end of the test if any log line carried an authenticated uid.
func Open(tb testing.TB, unit apix.Unit, deps Deps) *Kit {
	tb.Helper()
	kit, err := Mount(unit, deps)
	if err != nil {
		tb.Fatal(err)
	}
	tb.Cleanup(func() {
		if kit.LeakedUID() {
			tb.Errorf("a log line contains an authenticated test uid:\n%s", kit.Logs())
		}
	})
	return kit
}

// as authenticates one class with another class's mechanism.
type as struct {
	inner apix.Authenticator
	class apix.AuthClass
}

func (a as) Authenticate(ctx context.Context, _ apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	return a.inner.Authenticate(ctx, a.class, in)
}

// recording remembers every tenant an authenticator accepted, for the log watch.
type recording struct {
	inner apix.Authenticator
	watch *watcher
}

func (r recording) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	principal, refused := r.inner.Authenticate(ctx, class, in)
	if refused == nil {
		r.watch.remember(principal.Tenant)
	}
	return principal, refused
}

// watcher is the shell's log sink in the kit. It keeps the lines and checks each for the
// uids the kit has authenticated.
type watcher struct {
	out    io.Writer
	mu     sync.Mutex
	buf    bytes.Buffer
	uids   []string
	leaked atomic.Bool
}

func (w *watcher) remember(uid string) {
	if uid == "" {
		return
	}
	w.mu.Lock()
	defer w.mu.Unlock()
	if !slices.Contains(w.uids, uid) {
		w.uids = append(w.uids, uid)
	}
}

func (w *watcher) Write(p []byte) (int, error) {
	w.mu.Lock()
	w.buf.Write(p)
	line := string(p)
	for _, uid := range w.uids {
		if strings.Contains(line, uid) {
			w.leaked.Store(true)
		}
	}
	w.mu.Unlock()
	if w.out != nil {
		return w.out.Write(p)
	}
	return len(p), nil
}

func (w *watcher) bytes() []byte {
	w.mu.Lock()
	defer w.mu.Unlock()
	return bytes.Clone(w.buf.Bytes())
}
