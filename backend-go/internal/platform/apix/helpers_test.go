package apix_test

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const (
	testAdminKey = "apitest-admin-key-0123456789abcdef" // the key python_vectors.py recorded with
	testUID      = "uid-test-1"
)

// Reasons of the unit these tests define.
const (
	reasonNotFound apix.Reason = "thing_not_found"
	reasonConflict apix.Reason = "thing_conflict"
)

// stubGate is the Gate port as a value: the marker each tenant has, or an error.
type stubGate struct {
	mu      sync.Mutex
	markers map[string]apix.Marker
	err     error
	reads   int
}

func (g *stubGate) Status(_ context.Context, tenant string) (apix.Marker, error) {
	g.mu.Lock()
	defer g.mu.Unlock()
	g.reads++
	if g.err != nil {
		return apix.Marker{}, g.err
	}
	return g.markers[tenant], nil
}

func (g *stubGate) set(tenant string, marker apix.Marker) {
	g.mu.Lock()
	defer g.mu.Unlock()
	if g.markers == nil {
		g.markers = map[string]apix.Marker{}
	}
	g.markers[tenant] = marker
}

// stubLimiter is the Limiter port as a value: an in-memory count per key, or an error.
type stubLimiter struct {
	mu     sync.Mutex
	counts map[string]int64
	keys   []string
	err    error
	shadow bool
}

func (l *stubLimiter) Take(_ context.Context, limit apix.RateLimit, key string) (apix.Count, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.err != nil {
		return apix.Count{}, l.err
	}
	if l.counts == nil {
		l.counts = map[string]int64{}
	}
	redisKey := "rl:" + limit.Name + ":" + key
	l.counts[redisKey]++
	l.keys = append(l.keys, redisKey)
	return apix.Count{
		Current: l.counts[redisKey], TTLSeconds: int64(limit.Window / time.Second), Max: int64(limit.Max), Shadow: l.shadow,
	}, nil
}

// userPolicy is a fully stated policy for a first-party user route.
func userPolicy() apix.Policy {
	return apix.Policy{
		Auth:         []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion:     apix.GateEnforced,
		RateLimit:    apix.NoRateLimit(),
		Timeout:      apix.TimeoutDefault,
		MaxBodyBytes: 1 << 10,
		Surface:      apix.SurfaceFirstPartyApp,
		DataDomain:   apix.DomainConversations,
	}
}

func publicPolicy() apix.Policy {
	p := userPolicy()
	p.Auth, p.Deletion, p.MaxBodyBytes = []apix.AuthClass{apix.AuthNone}, apix.GateNone, apix.BodyNone
	return p
}

// echo is a handler that answers with what it saw.
type echoed struct {
	Tenant string `json:"tenant"`
	Class  string `json:"class"`
	Body   string `json:"body"`
	ID     string `json:"id"`
}

func echo(_ context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	return apix.Output{Body: echoed{
		Tenant: call.Tenant(), Class: call.Principal().Class.String(), Body: string(in.Body), ID: in.Path("id"),
	}}, nil
}

func route(method, pattern string, policy apix.Policy, handle apix.HandlerFunc) apix.Route {
	return apix.Route{Method: method, Pattern: pattern, Policy: policy, Handle: handle}
}

func unitOf(routes ...apix.Route) apix.Unit {
	return apix.Unit{Name: "things", Routes: routes, Reasons: []apix.Reason{reasonNotFound, reasonConflict}}
}

// bench is a real apix.Server with the test unit mounted.
type bench struct {
	server   *apix.Server
	handler  http.Handler
	registry *prometheus.Registry
	logs     *lockedBuffer
	gate     *stubGate
	limiter  *stubLimiter
}

type benchOption func(*apix.Config, *apix.Authenticators, *clock.Clock)

func withTimeout(d time.Duration) benchOption {
	return func(cfg *apix.Config, _ *apix.Authenticators, _ *clock.Clock) {
		for class := range cfg.Timeouts {
			cfg.Timeouts[class] = d
		}
	}
}

func withClock(c clock.Clock) benchOption {
	return func(_ *apix.Config, _ *apix.Authenticators, target *clock.Clock) { *target = c }
}

func withConfig(edit func(*apix.Config)) benchOption {
	return func(cfg *apix.Config, _ *apix.Authenticators, _ *clock.Clock) { edit(cfg) }
}

func withAuth(class apix.AuthClass, authenticator apix.Authenticator) benchOption {
	return func(_ *apix.Config, auth *apix.Authenticators, _ *clock.Clock) { (*auth)[class] = authenticator }
}

func newServer(t *testing.T, options ...benchOption) *bench {
	t.Helper()
	admin, err := apix.NewAdminKey(testAdminKey, true)
	if err != nil {
		t.Fatal(err)
	}
	auth := make(apix.Authenticators)
	auth[apix.AuthFirebaseUser], auth[apix.AuthAdminKeyUID], auth[apix.AuthAdminKey] = firebaseStub{}, admin, admin
	cfg := apix.Config{Timeouts: apix.DefaultTimeouts(), MaxSeries: 10_000, LogSalt: []byte("0123456789abcdef-test-salt")}
	var c clock.Clock = clock.System{}
	for _, option := range options {
		option(&cfg, &auth, &c)
	}
	b := &bench{registry: prometheus.NewRegistry(), logs: &lockedBuffer{}, gate: &stubGate{}, limiter: &stubLimiter{}}
	b.server, err = apix.New(cfg, auth, b.gate, b.limiter, b.registry, c, slog.New(slog.NewJSONHandler(b.logs, nil)))
	if err != nil {
		t.Fatal(err)
	}
	b.handler = b.server.Handler()
	return b
}

func newBench(t *testing.T, unit apix.Unit, options ...benchOption) *bench {
	t.Helper()
	b := newServer(t, options...)
	if err := b.server.Mount(unit); err != nil {
		t.Fatal(err)
	}
	return b
}

// firebaseStub stands for the Firebase verifier: it refuses everything, the way Python's
// verify_id_token refused every token while the vectors were recorded. A user request in
// these tests authenticates through the admin impersonation form, as the parity harness does.
type firebaseStub struct{}

func (firebaseStub) Authenticate(_ context.Context, _ apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	switch in.Header("Authorization") {
	case "":
		return apix.Principal{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Authorization header not found"}
	default:
		return apix.Principal{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Invalid authorization token"}
	}
}

type request struct {
	method, path string
	body         string
	headers      map[string]string
	uid          string
}

func (b *bench) do(t *testing.T, req request) *httptest.ResponseRecorder {
	t.Helper()
	return b.doContext(t, t.Context(), req)
}

func (b *bench) doContext(t *testing.T, ctx context.Context, req request) *httptest.ResponseRecorder {
	t.Helper()
	var body io.Reader
	if req.body != "" {
		body = strings.NewReader(req.body)
	}
	r := httptest.NewRequestWithContext(ctx, req.method, req.path, body)
	if req.uid != "" {
		r.Header.Set("Authorization", "Bearer "+testAdminKey+req.uid)
	}
	for name, value := range req.headers {
		r.Header.Set(name, value)
	}
	w := httptest.NewRecorder()
	b.handler.ServeHTTP(w, r)
	return w
}

// counter is the value of one series of a counter family; 0 when the series does not exist.
func (b *bench) counter(t *testing.T, family string, want map[string]string) float64 {
	t.Helper()
	families, err := b.registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, f := range families {
		if f.GetName() != family {
			continue
		}
	series:
		for _, metric := range f.GetMetric() {
			for _, pair := range metric.GetLabel() {
				if value, named := want[pair.GetName()]; named && value != pair.GetValue() {
					continue series
				}
			}
			return metric.GetCounter().GetValue()
		}
	}
	return 0
}

// requests is the value of omi_api_requests_total for one label set.
func (b *bench) requests(t *testing.T, unit, routePattern, method, class string, reason apix.Reason) float64 {
	t.Helper()
	return b.counter(t, "omi_api_requests_total", map[string]string{
		"unit": unit, "route": routePattern, "method": method, "status_class": class, "reason": string(reason),
	})
}

// seriesWithReason counts the request-counter series that carry a reason.
func (b *bench) seriesWithReason(t *testing.T, reason apix.Reason) int {
	t.Helper()
	families, err := b.registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	count := 0
	for _, f := range families {
		if f.GetName() != "omi_api_requests_total" {
			continue
		}
		for _, metric := range f.GetMetric() {
			for _, pair := range metric.GetLabel() {
				if pair.GetName() == "reason" && pair.GetValue() == string(reason) {
					count++
				}
			}
		}
	}
	return count
}

// inflight is the omi_api_inflight gauge for the test unit.
func (b *bench) inflight(t *testing.T) float64 {
	t.Helper()
	families, err := b.registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	total := 0.0
	for _, f := range families {
		if f.GetName() != "omi_api_inflight" {
			continue
		}
		for _, metric := range f.GetMetric() {
			total += metric.GetGauge().GetValue()
		}
	}
	return total
}

func (b *bench) fallbacks(t *testing.T, outcome string) float64 {
	t.Helper()
	return b.counter(t, "omi_api_limiter_fallback_total", map[string]string{"unit": "things", "outcome": outcome})
}

// lockedBuffer is a log sink safe for the server's goroutines.
type lockedBuffer struct {
	mu  sync.Mutex
	buf bytes.Buffer
}

func (l *lockedBuffer) Write(p []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.buf.Write(p)
}

func (l *lockedBuffer) String() string {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.buf.String()
}

// lines returns the request log lines, decoded.
func (l *lockedBuffer) lines(t *testing.T) []map[string]any {
	t.Helper()
	var out []map[string]any
	for line := range strings.SplitSeq(strings.TrimSpace(l.String()), "\n") {
		if line == "" {
			continue
		}
		var fields map[string]any
		if err := json.Unmarshal([]byte(line), &fields); err != nil {
			t.Fatalf("log line is not JSON: %q", line)
		}
		if fields["msg"] == "request" {
			out = append(out, fields)
		}
	}
	return out
}

// pythonVectors is testdata/python_vectors.json, recorded from the real Python functions.
type pythonVectors struct {
	Gate struct {
		Markers []struct {
			Marker struct {
				Exists bool `json:"exists"`
				Raw    any  `json:"raw"`
			} `json:"marker"`
			Python pythonResult `json:"python"`
		} `json:"markers"`
		Unreadable pythonResult `json:"unreadable"`
	} `json:"gate"`
	Bearer []struct {
		Authorization *string      `json:"authorization"`
		Python        pythonResult `json:"python"`
	} `json:"bearer"`
	Admin []struct {
		Presented *string `json:"presented"`
		Python    bool    `json:"python"`
	} `json:"admin"`
	OIDC []struct {
		Name     string            `json:"name"`
		Audience string            `json:"audience"`
		Invoker  string            `json:"invoker"`
		Headers  map[string]string `json:"headers"`
		Claims   map[string]any    `json:"claims"`
		Python   pythonResult      `json:"python"`
	} `json:"oidc"`
	RateLimit struct {
		Outage struct {
			FailOpen   pythonResult `json:"fail_open"`
			FailClosed pythonResult `json:"fail_closed"`
		} `json:"outage"`
		Shadow []pythonResult `json:"shadow"`
	} `json:"rate_limit"`
	Timeout struct {
		Now  float64 `json:"now"`
		Skew []struct {
			Header *string        `json:"header"`
			Status int            `json:"status"`
			Body   map[string]any `json:"body"`
		} `json:"skew"`
		Deadline struct {
			Status      int     `json:"status"`
			Body        string  `json:"body"`
			ContentType *string `json:"content_type"`
		} `json:"deadline"`
	} `json:"timeout"`
	FastAPI map[string]struct {
		Status      int    `json:"status"`
		Body        any    `json:"body"`
		Allow       string `json:"allow"`
		ContentType string `json:"content_type"`
	} `json:"fastapi"`
	CORS struct {
		Allowed []string `json:"allowed_origins"`
		Cases   []struct {
			Name    string            `json:"name"`
			Method  string            `json:"method"`
			Headers map[string]string `json:"headers"`
			Status  int               `json:"status"`
			Body    string            `json:"body"`
			CORS    map[string]string `json:"cors_headers"`
		} `json:"cases"`
	} `json:"cors"`
}

type pythonResult struct {
	Returned any               `json:"returned"`
	Status   int               `json:"status"`
	Detail   any               `json:"detail"`
	Headers  map[string]string `json:"headers"`
}

func loadVectors(t *testing.T) pythonVectors {
	t.Helper()
	data, err := os.ReadFile("testdata/python_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v pythonVectors
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	if len(v.Gate.Markers) == 0 || len(v.Bearer) == 0 || len(v.OIDC) == 0 {
		t.Fatal("python_vectors.json is missing sections: re-record it")
	}
	return v
}

// sameBody reports whether a response body is the JSON Python sent. Both sides are decoded
// and re-encoded, so object key order does not matter and numbers compare by value.
func sameBody(t *testing.T, got []byte, want any) bool {
	t.Helper()
	wantBytes, err := json.Marshal(want)
	if err != nil {
		t.Fatal(err)
	}
	canon := func(raw []byte) (string, bool) {
		var decoded any
		if err := json.Unmarshal(raw, &decoded); err != nil {
			return string(raw), false
		}
		out, err := json.Marshal(decoded)
		if err != nil {
			t.Fatal(err)
		}
		return string(out), true
	}
	g, isJSON := canon(got)
	w, _ := canon(wantBytes)
	if !isJSON || g != w {
		t.Logf("got  %s\nwant %s", g, w)
		return false
	}
	return true
}

func detailOf(value any) map[string]any { return map[string]any{"detail": value} }
