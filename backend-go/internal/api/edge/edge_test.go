package edge

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// These tests drive each route's handler as apix.Typed built it: decode, handler, encode.
// The shell (authentication, the deletion gate, the rate limit) is apix's and is not yet
// built on the integration branch; when apitest.Handler serves, the same cases run through
// it. The stand-ins below are the ports, as the reference job kind's tests have theirs.

const testUID = "uid-test-1"

var errStore = errors.New("store down")

type flagStore struct{ snap rules.FlagSnapshot }

func (f flagStore) Snapshot(context.Context, apix.Call) rules.FlagSnapshot { return f.snap }

type trendStore struct {
	categories []rules.TrendCategory
	topics     map[string][]rules.TrendTopic
	failOn     string
}

func (s trendStore) Categories(context.Context, apix.Call) ([]rules.TrendCategory, error) {
	if s.failOn == "categories" {
		return nil, errStore
	}
	return s.categories, nil
}

func (s trendStore) Topics(_ context.Context, _ apix.Call, id string) ([]rules.TrendTopic, error) {
	if s.failOn == id {
		return nil, errStore
	}
	return s.topics[id], nil
}

// mapCache is a cache whose lock answers as scripted. arriveAfter makes a render appear on
// the nth read, as another request's render would.
type mapCache struct {
	entries     map[string][]byte
	lock        LockState
	gets        int
	puts        int
	unlocks     int
	arriveAfter int
	arriving    []byte
}

func (c *mapCache) Get(_ context.Context, _ apix.Call, key string) ([]byte, bool) {
	c.gets++
	if c.arriveAfter > 0 && c.gets >= c.arriveAfter {
		return c.arriving, true
	}
	image, found := c.entries[key]
	return image, found
}

func (c *mapCache) Put(_ context.Context, _ apix.Call, key string, image []byte) {
	c.puts++
	if c.entries == nil {
		c.entries = map[string][]byte{}
	}
	c.entries[key] = image
}

func (c *mapCache) Lock(context.Context, apix.Call, string) LockState { return c.lock }

func (c *mapCache) Unlock(context.Context, apix.Call, string) { c.unlocks++ }

type mapRenderer struct {
	calls int
	last  RenderRequest
	err   error
}

func (m *mapRenderer) Render(_ context.Context, _ apix.Call, req RenderRequest) ([]byte, error) {
	m.calls++
	m.last = req
	if m.err != nil {
		return nil, m.err
	}
	return []byte("png:rendered"), nil
}

type metricsSource struct{ err error }

func (m metricsSource) Expose(context.Context, apix.Call) (string, []byte, error) {
	return "text/plain; version=0.0.4; charset=utf-8", []byte("up 1\n"), m.err
}

type rig struct {
	t     *testing.T
	cache *mapCache
	maps  *mapRenderer
	ports Ports
}

func newRig(t *testing.T) *rig {
	t.Helper()
	r := &rig{t: t, cache: &mapCache{lock: LockAcquired}, maps: &mapRenderer{}}
	r.ports = Ports{
		Flags: flagStore{}, Trends: trendStore{}, MapCache: r.cache, Maps: r.maps, Metrics: metricsSource{},
		Clock:  clock.Fixed{T: time.Date(2026, 12, 10, 22, 0, 0, 123456000, time.UTC)},
		Config: Config{MetricsSecret: "metrics-secret-for-tests", FlagsMaxAge: DefaultFlagsMaxAge},
	}
	return r
}

// request is one request as the shell would hand it to a handler.
type request struct {
	query  map[string][]string
	path   map[string]string
	header map[string]string
	body   string
}

type response struct {
	status int
	reason apix.Reason
	body   string
	header map[string]string
}

type buffer struct{ bytes.Buffer }

func (*buffer) Flush() error { return nil }

func (r *rig) route(method, pattern string) apix.Route {
	r.t.Helper()
	for _, route := range Unit(r.ports).Routes {
		if route.Method == method && route.Pattern == pattern {
			return route
		}
	}
	r.t.Fatalf("no route %s %s", method, pattern)
	return apix.Route{}
}

// do runs one route's handler and renders the outcome the way the shell would: an
// *apix.Error becomes its status and {"detail": ...}; an Output becomes its body.
func (r *rig) do(method, pattern string, req request) response {
	r.t.Helper()
	in := apix.Input{
		Path:   func(name string) string { return req.path[name] },
		Query:  func(name string) []string { return req.query[name] },
		Header: func(name string) string { return req.header[name] },
		Body:   []byte(req.body),
	}
	out, err := r.route(method, pattern).Handle(r.t.Context(), apitest.CallForTest(r.t, testUID), in)
	var refused *apix.Error
	switch {
	case errors.As(err, &refused):
		return response{
			status: refused.Status, reason: refused.Reason, header: refused.Header,
			body: marshal(r.t, map[string]any{"detail": refused.Detail}),
		}
	case err != nil:
		return response{status: 500, reason: apix.ReasonUnknown}
	}
	res := response{status: out.Status, reason: apix.ReasonOK, header: out.Header}
	if res.status == 0 {
		res.status = 200
	}
	switch {
	case out.Stream != nil:
		var sink buffer
		if err := out.Stream(r.t.Context(), &sink); err != nil {
			r.t.Fatalf("stream: %v", err)
		}
		res.body = sink.String()
	case out.Body != nil:
		res.body = marshal(r.t, out.Body)
	}
	return res
}

func marshal(t *testing.T, v any) string {
	t.Helper()
	raw, err := json.Marshal(v)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}
	return string(raw)
}

// issues reads the type and location of each entry of a 422 body.
func issues(t *testing.T, body string) []string {
	t.Helper()
	var decoded struct {
		Detail []struct {
			Type string `json:"type"`
			Loc  []any  `json:"loc"`
		} `json:"detail"`
	}
	if err := json.Unmarshal([]byte(body), &decoded); err != nil {
		t.Fatalf("422 body %q: %v", body, err)
	}
	out := make([]string, len(decoded.Detail))
	for i, issue := range decoded.Detail {
		out[i] = issue.Type + "@" + marshal(t, issue.Loc)
	}
	return out
}

func equal(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}
