package authfences

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type readRoot func(context.Context, docstore.Live, []string, any) (bool, error)

func (r readRoot) ReadTenantRoot(ctx context.Context, live docstore.Live, mask []string, dst any) (bool, error) {
	return r(ctx, live, mask, dst)
}

type emulatorReader struct {
	store *docstore.Store
	calls atomic.Int64
}

// The captain supplies the wire-level projection. This test bridge uses a real
// Firestore transaction and projects its result before passing it to the adapter.
func (r *emulatorReader) ReadTenantRoot(ctx context.Context, live docstore.Live, mask []string, dst any) (bool, error) {
	fields, ok := dst.(*map[string]any)
	if !ok || !slices.Equal(mask, []string{"byok"}) {
		return false, docstore.ErrPath
	}
	ref, err := docstore.Doc("users", live.Tenant())
	if err != nil {
		return false, err
	}
	r.calls.Add(1)
	var raw map[string]any
	var found bool
	err = r.store.FencedRead(ctx, live, live.Tenant(), func(tx *docstore.Tx) error {
		var readErr error
		found, readErr = tx.Get(ref, &raw)
		return readErr
	})
	if err == nil && found {
		*fields = map[string]any{}
		if byok, exists := raw["byok"]; exists {
			(*fields)["byok"] = byok
		}
	}
	return found, err
}

type emulatorClock struct{ offset atomic.Int64 }

func (c *emulatorClock) Now() time.Time                       { return fixedNow().Add(time.Duration(c.offset.Load())) }
func (*emulatorClock) After(d time.Duration) <-chan time.Time { return clock.Fixed{}.After(d) }

type gateReader struct{ store *docstore.Store }

func (g gateReader) Status(ctx context.Context, uid string) (apix.Marker, error) {
	marker, err := g.store.ReadDeletionMarker(ctx, uid)
	return apix.Marker{Exists: marker != nil, Status: marker["wipe_status"]}, err
}

type devAuth struct{ uid string }

func (a devAuth) Authenticate(_ context.Context, _ apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	if in.Header("X-Test-Dev") != "yes" {
		return apix.Principal{}, &apix.Error{Status: http.StatusUnauthorized, Reason: apix.ReasonUnauthenticated}
	}
	return apix.Principal{Tenant: a.uid, Scopes: []string{"fixture.read"}, RateKey: "fixture-rate"}, nil
}

func seedUser(t *testing.T, b docstoretest.Bench, uid string, fields map[string]any) {
	t.Helper()
	if _, err := b.Raw.Collection("users").Doc(uid).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func enrolment(fp string, seen time.Time) map[string]any {
	return map[string]any{"byok": map[string]any{
		"active": true, "last_seen_at": seen, "fingerprints": map[string]any{"openai": fp},
	}}
}

func byokHeaders(value ...string) http.Header { return http.Header{"X-Byok-Openai": value} }

func emulatorServer(t *testing.T, reader TenantRootReader, c clock.Clock, deps apitest.Deps, routes ...apix.Route) (http.Handler, []apix.Fence, *prometheus.Registry) {
	t.Helper()
	registry := prometheus.NewRegistry()
	fences, err := Fences("", reader, c, registry)
	if err != nil {
		t.Fatal(err)
	}
	deps.Fences = fences
	deps.Clock = c
	if deps.Gate == nil {
		deps.Gate = apitest.OpenGate{}
	}
	if deps.Limiter == nil {
		deps.Limiter = apitest.Unlimited{}
	}
	if len(routes) == 0 {
		routes = []apix.Route{byokRoute(validatePath, apix.BYOKValidate, apix.AuthFirebaseUser)}
	}
	kit := apitest.Open(t, byokTestUnit(routes...), deps)
	return kit.Handler(), fences, registry
}

func wantMetric(t *testing.T, reg *prometheus.Registry, name, result string, want float64) {
	t.Helper()
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	var got float64
	for _, family := range families {
		if family.GetName() != name {
			continue
		}
		for _, metric := range family.GetMetric() {
			if result == "" {
				got += metric.GetCounter().GetValue()
				continue
			}
			for _, label := range metric.GetLabel() {
				if label.GetName() == "result" && label.GetValue() == result {
					got += metric.GetCounter().GetValue()
				}
			}
		}
	}
	if got != want {
		t.Errorf("%s{%s} = %v, want %v", name, result, got, want)
	}
}

func TestEmulatorBYOKHeadersAndRecovery(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	reader := &emulatorReader{store: b.Store}
	seedUser(t, b, testUID, map[string]any{"byok": map[string]any{
		"active": true, "last_seen_at": fixedNow(), "fingerprints": map[string]any{"openai": openaiFP, "anthropic": anthropicFP},
	}})
	h, _, metrics := emulatorServer(t, reader, clock.Fixed{T: fixedNow()}, apitest.Deps{},
		byokRoute(validatePath, apix.BYOKValidate, apix.AuthAdminKeyUID),
		byokRoute(recoveryTestPath, apix.BYOKRecovery, apix.AuthFirebaseUser))

	for _, headers := range []http.Header{nil, byokHeaders(""), byokHeaders("", openaiFixture), {"X-Byok-Unknown": {"unrecognised"}}} {
		wantKeys(t, serveBYOK(t.Context(), h, validatePath, testUID, headers))
	}
	if got := reader.calls.Load(); got != 0 {
		t.Fatalf("b1/b2: no or empty BYOK headers caused %d reads", got)
	}
	header := byokHeaders(openaiFixture, "ignored-second-value")
	header.Set("X-BYOK-Anthropic", anthropicFixture)
	header.Set("X-BYOK-Deepgram", "ignored-unenrolled-provider")
	wantKeys(t, serveBYOK(t.Context(), h, validatePath, testUID, header), "anthropic", "openai")
	wantKeys(t, serveBYOK(t.Context(), h, recoveryTestPath, testUID, header), "anthropic", "openai")
	got := serveBYOK(t.Context(), h, validatePath, testUID, byokHeaders(openaiFixture))
	wantDetail(t, got, "BYOK key header missing for enrolled provider: anthropic")
	header.Set("X-BYOK-OpenAI", "wrong")
	wantDetail(t, serveBYOK(t.Context(), h, validatePath, testUID, header), "BYOK key fingerprint mismatch for provider: openai")
	wantKeys(t, serveBYOK(t.Context(), h, recoveryTestPath, testUID, header))
	wantMetric(t, metrics, "apid_byok_state_reads_total", "miss", 1)
}

func wantDetail(t *testing.T, got *httptest.ResponseRecorder, detail string) {
	t.Helper()
	if got.Code != http.StatusForbidden || got.Header().Get("Content-Type") != "application/json" ||
		strings.TrimSpace(got.Body.String()) != `{"detail":"`+detail+`"}` {
		t.Fatalf("response = %d %s, want BYOK 403 %q", got.Code, got.Body, detail)
	}
}

func TestEmulatorBYOKStateShapes(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	reader := &emulatorReader{store: b.Store}
	h, _, metrics := emulatorServer(t, reader, clock.Fixed{T: fixedNow()}, apitest.Deps{})
	for _, tc := range []struct {
		uid  string
		root map[string]any
	}{
		{uid: "uid-test-byok-missing-doc"},
		{uid: "uid-test-byok-missing-field", root: map[string]any{"unrelated": "ignored"}},
		{uid: "uid-test-byok-null-field", root: map[string]any{"byok": nil}},
		{uid: "uid-test-byok-non-map", root: map[string]any{"byok": "invalid"}},
	} {
		if tc.root != nil {
			seedUser(t, b, tc.uid, tc.root)
		}
		wantKeys(t, serveBYOK(t.Context(), h, validatePath, tc.uid, byokHeaders(openaiFixture)))
	}
	for _, tc := range []struct {
		suffix            string
		active, seen, fps any
		want              []string
	}{
		{"b4_false", false, fixedNow(), nil, nil},
		{"b5_integer", int64(1), fixedNow(), map[string]any{"openai": openaiFP}, []string{"openai"}},
		{"b5_float", -0.5, fixedNow(), map[string]any{"openai": openaiFP}, []string{"openai"}},
		{"b5_string", "x", fixedNow(), map[string]any{"openai": openaiFP}, []string{"openai"}},
		{"b5_array", []any{"x"}, fixedNow(), map[string]any{"openai": openaiFP}, []string{"openai"}},
		{"b5_map", map[string]any{"x": false}, fixedNow(), map[string]any{"openai": openaiFP}, []string{"openai"}},
		{"b5_timestamp", time.Time{}, fixedNow(), map[string]any{"openai": openaiFP}, []string{"openai"}},
		{"b5_empty_array", []any{}, fixedNow(), nil, nil},
		{"b5_empty_map", map[string]any{}, fixedNow(), nil, nil},
		{"b5_null", nil, fixedNow(), nil, nil},
		{"b6_string_timestamp", true, "2026-01-15T00:00:00Z", nil, nil},
		{"b6_missing_timestamp", true, nil, nil, nil},
		{"b13_list_fingerprints", true, fixedNow(), []any{}, nil},
		{"b13_numeric_fingerprint", true, fixedNow(), map[string]any{"openai": int64(3)}, nil},
		{"b13_non_ascii", true, fixedNow(), map[string]any{"openai": "é"}, nil},
		{"b15_no_fingerprints", true, fixedNow(), nil, nil},
	} {
		uid := "uid-test-byok-" + tc.suffix
		fields := map[string]any{"active": tc.active}
		if tc.seen != nil {
			fields["last_seen_at"] = tc.seen
		}
		if tc.fps != nil {
			fields["fingerprints"] = tc.fps
		} else if tc.suffix != "b15_no_fingerprints" {
			// A matching fingerprint detects an accidental grant in inactive cases.
			fields["fingerprints"] = map[string]any{"openai": openaiFP}
		}
		seedUser(t, b, uid, map[string]any{"byok": fields})
		wantKeys(t, serveBYOK(t.Context(), h, validatePath, uid, byokHeaders(openaiFixture)), tc.want...)
	}
	wantMetric(t, metrics, "apid_byok_state_reads_total", "malformed", 5)
}

func TestEmulatorCacheExpiryAndInvalidation(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	reader := &emulatorReader{store: b.Store}
	c := &emulatorClock{}
	seedUser(t, b, testUID, enrolment(openaiFP, fixedNow().Add(-7*24*time.Hour)))
	h, fences, metrics := emulatorServer(t, reader, c, apitest.Deps{})
	fence, ok := fences[0].(*BYOK)
	if !ok {
		t.Fatal("Fences did not wire BYOK")
	}

	headers := byokHeaders(openaiFixture)
	wantKeys(t, serveBYOK(t.Context(), h, validatePath, testUID, headers), "openai")
	c.offset.Store(int64(time.Millisecond))
	wantKeys(t, serveBYOK(t.Context(), h, validatePath, testUID, headers))
	if got := reader.calls.Load(); got != 1 {
		t.Fatalf("e1: two requests within TTL made %d reads", got)
	}
	seedUser(t, b, testUID, enrolment(rotatedFP, fixedNow()))
	c.offset.Store(int64(30*time.Second + time.Millisecond))
	wantKeys(t, serveBYOK(t.Context(), h, validatePath, testUID, byokHeaders(rotatedFixture)), "openai")
	if got := reader.calls.Load(); got != 2 {
		t.Fatalf("e1: after TTL expiry got %d reads, want 2", got)
	}

	seedUser(t, b, testUID, enrolment(openaiFP, fixedNow()))
	fence.Invalidate(testUID)
	wantKeys(t, serveBYOK(t.Context(), h, validatePath, testUID, headers), "openai")
	if got := reader.calls.Load(); got != 3 {
		t.Fatalf("e4: after invalidation got %d reads, want 3", got)
	}
	wantMetric(t, metrics, "apid_byok_state_reads_total", "miss", 3)
	wantMetric(t, metrics, "apid_byok_state_reads_total", "hit", 1)
}

func TestEmulatorConcurrentMissesCoalesce(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	reader := &emulatorReader{store: b.Store}
	seedUser(t, b, testUID, enrolment(openaiFP, fixedNow()))
	release := make(chan struct{})
	unblock := sync.OnceFunc(func() { close(release) })
	defer unblock()
	started := make(chan struct{})
	var attempts atomic.Int64
	root := readRoot(func(ctx context.Context, live docstore.Live, mask []string, dst any) (bool, error) {
		if attempts.Add(1) == 1 {
			close(started)
		}
		select {
		case <-release:
			return reader.ReadTenantRoot(ctx, live, mask, dst)
		case <-ctx.Done():
			return false, ctx.Err()
		}
	})
	h, _, metrics := emulatorServer(t, root, clock.Fixed{T: fixedNow()}, apitest.Deps{})
	var launched sync.WaitGroup
	launched.Add(50)
	responses := make(chan *httptest.ResponseRecorder, 50)
	for range cap(responses) {
		go func() {
			launched.Done()
			responses <- serveBYOK(t.Context(), h, validatePath, testUID, byokHeaders(openaiFixture))
		}()
	}
	launched.Wait()
	waitForSignal(t, started)

	// A waiting request owns its shorter deadline and cannot start a second lookup.
	short, cancel := context.WithTimeout(t.Context(), 35*time.Millisecond)
	defer cancel()
	wantKeys(t, serveBYOK(short, h, validatePath, testUID, byokHeaders(openaiFixture)))
	unblock()
	for range cap(responses) {
		wantKeys(t, <-responses, "openai")
	}
	if n := attempts.Load(); n != 1 {
		t.Errorf("e2: concurrent requests attempted %d reads, want 1", n)
	}
	wantMetric(t, metrics, "apid_byok_state_reads_total", "miss", 1)
}

func TestEmulatorReadTimeoutClearsAndRetries(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	reader := &emulatorReader{store: b.Store}
	seedUser(t, b, testUID, enrolment(openaiFP, fixedNow()))
	var attempts atomic.Int64
	root := readRoot(func(ctx context.Context, live docstore.Live, mask []string, dst any) (bool, error) {
		if attempts.Add(1) == 1 {
			<-ctx.Done()
			return false, ctx.Err()
		}
		return reader.ReadTenantRoot(ctx, live, mask, dst)
	})
	h, _, metrics := emulatorServer(t, root, clock.Fixed{T: fixedNow()}, apitest.Deps{})
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	start := time.Now()
	wantKeys(t, serveBYOK(ctx, h, validatePath, testUID, byokHeaders(openaiFixture)))
	if elapsed := time.Since(start); elapsed >= 4*time.Second {
		t.Errorf("e3: BYOK deadline did not bound read below the request deadline: %v", elapsed)
	}
	wantMetric(t, metrics, "apid_byok_state_reads_total", "error", 1)
	wantKeys(t, serveBYOK(t.Context(), h, validatePath, testUID, byokHeaders(openaiFixture)), "openai")
	if attempts.Load() != 2 || reader.calls.Load() != 1 {
		t.Fatal("e3: failed read was cached or the next request failed to reach Firestore")
	}
}

func TestEmulatorInvalidationDetachesAnOlderRead(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	reader := &emulatorReader{store: b.Store}
	seedUser(t, b, testUID, enrolment(openaiFP, fixedNow()))
	snapshotRead := make(chan struct{})
	release := make(chan struct{})
	unblock := sync.OnceFunc(func() { close(release) })
	defer unblock()
	var attempts atomic.Int64
	root := readRoot(func(ctx context.Context, live docstore.Live, mask []string, dst any) (bool, error) {
		attempt := attempts.Add(1)
		found, err := reader.ReadTenantRoot(ctx, live, mask, dst)
		if attempt == 1 {
			close(snapshotRead)
			select {
			case <-release:
			case <-ctx.Done():
			}
		}
		return found, err
	})
	h, fences, _ := emulatorServer(t, root, clock.Fixed{T: fixedNow()}, apitest.Deps{})
	fence, ok := fences[0].(*BYOK)
	if !ok {
		t.Fatal("Fences did not wire BYOK")
	}
	done := make(chan *httptest.ResponseRecorder, 1)
	go func() {
		done <- serveBYOK(t.Context(), h, validatePath, testUID, byokHeaders(openaiFixture))
	}()
	waitForSignal(t, snapshotRead)
	seedUser(t, b, testUID, enrolment(rotatedFP, fixedNow()))
	fence.Invalidate(testUID)
	wantKeys(t, serveBYOK(t.Context(), h, validatePath, testUID, byokHeaders(rotatedFixture)), "openai")
	// Unblock before checking the newer cached enrolment was not overwritten.
	unblock()
	wantKeys(t, <-done)
	wantKeys(t, serveBYOK(t.Context(), h, validatePath, testUID, byokHeaders(rotatedFixture)), "openai")
	if reader.calls.Load() != 2 {
		t.Fatalf("e4: reads = %d, want 2", reader.calls.Load())
	}
}

type redisSlots struct{ client *redisx.Client }

func (r redisSlots) Take(ctx context.Context, limit apix.RateLimit, uid string) (apix.Count, error) {
	value, err := r.client.Do(ctx, "INCR", "rl:"+limit.Name+":"+uid)
	if err != nil {
		return apix.Count{}, err
	}
	return apix.Count{Current: value.Int, TTLSeconds: 60, Max: int64(limit.Max)}, nil
}

func TestEmulatorGateFenceLimiterOrderingAndAuthClass(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	redis := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "uid-test-byok-order-")
	b.Mark(t, uid, map[string]any{"wipe_status": "pending_deletion"})
	seedUser(t, b, uid, enrolment(openaiFP, fixedNow()))
	reader := &emulatorReader{store: b.Store}
	route := byokRoute(validatePath, apix.BYOKValidate, apix.AuthDevAPIKey, apix.AuthFirebaseUser)
	route.Policy.RateLimit = apix.RateLimit{Name: "byok_fixture", Subject: apix.SubjectUID, Max: 10, Window: time.Minute, Outage: apix.OutageRefuse}
	auth := make(apix.Authenticators)
	auth[apix.AuthDevAPIKey] = devAuth{uid}
	h, _, _ := emulatorServer(t, reader, clock.Fixed{T: fixedNow()}, apitest.Deps{
		Gate: gateReader{b.Store}, Limiter: redisSlots{redis}, Auth: auth,
	}, route)
	headers := byokHeaders("incorrect")
	got := serveBYOK(t.Context(), h, validatePath, uid, headers)
	if got.Code != http.StatusForbidden || !strings.Contains(got.Body.String(), "account_pending_deletion") || reader.calls.Load() != 0 {
		t.Fatalf("e5: deletion should win without reading BYOK, got %d %s", got.Code, got.Body)
	}
	if _, err := b.Raw.Collection(docstore.MarkerCollection).Doc(uid).Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	wantDetail(t, serveBYOK(t.Context(), h, validatePath, uid, headers), "BYOK key fingerprint mismatch for provider: openai")
	if reads := reader.calls.Load(); reads != 1 {
		t.Fatalf("expected one BYOK read, got %d", reads)
	}

	// The accepted developer-key class skips BYOK, even on a route that also accepts Firebase.
	headers.Set("X-Test-Dev", "yes")
	wantKeys(t, serveBYOK(t.Context(), h, validatePath, uid, headers))
	if reads := reader.calls.Load(); reads != 1 {
		t.Fatalf("e8: developer-key request caused a BYOK read, total=%d", reads)
	}
	gotCounter, err := redis.Do(t.Context(), "GET", "rl:byok_fixture:"+uid)
	if err != nil || gotCounter.Str != "1" {
		t.Fatalf("e6: Redis got %+v err=%v, want just the accepted request's slot", gotCounter, err)
	}
}

func waitForSignal(t *testing.T, ready <-chan struct{}) {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 8*time.Second)
	defer cancel()
	select {
	case <-ready:
	case <-ctx.Done():
		t.Fatal("timed out waiting for the Firestore request")
	}
}
