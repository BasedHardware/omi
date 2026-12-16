package synchttp

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

const sessionID = "bp_go_0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

// markerReads counts the shell's deletion-marker reads: one Firestore get each in apid.
type markerReads struct {
	reads  *int
	marker apix.Marker
	err    error
}

func (g markerReads) Status(context.Context, string) (apix.Marker, error) {
	*g.reads++
	return g.marker, g.err
}

type sessionLookup struct {
	unused
	status Status
	found  bool
	err    error
	calls  *int
}

func (l sessionLookup) Lookup(_ context.Context, _ apix.Call, id string, _ bool) (Status, bool, error) {
	*l.calls++
	if id != l.status.JobID {
		return Status{}, false, l.err
	}
	return l.status, l.found, l.err
}

type pollLimiter struct {
	unused
	polls  *int
	refuse bool
	err    error
}

func (p pollLimiter) Poll(context.Context, apix.Call) (bool, error) {
	*p.polls++
	return !p.refuse, p.err
}

type pollProbe struct {
	reads, lookups, polls int
	polled, throttled     int
}

func (p *pollProbe) serve(t *testing.T, ports Ports, gate markerReads, path string) *httptest.ResponseRecorder {
	t.Helper()
	gate.reads = &p.reads
	u, err := StatusPollUnit(ports)
	if err != nil {
		t.Fatal(err)
	}
	kit := apitest.Open(t, u, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}})
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
	req.Header.Set("Authorization", apitest.Bearer("poll-owner"))
	w := httptest.NewRecorder()
	kit.Handler().ServeHTTP(w, req)
	return w
}

func (p *pollProbe) ports(lookup sessionLookup, limiter pollLimiter) Ports {
	lookup.calls, limiter.polls = &p.lookups, &p.polls
	return Ports{Processor: lookup, Cache: limiter, Polled: func(throttled bool) {
		p.polled++
		if throttled {
			p.throttled++
		}
	}}
}

const retrying = `{"detail":"Sync recovery finalization is retrying; local audio remains available."}`

// Any id outside bp_go_[a-f0-9]{64} reached apid only by a misroute. It is retried (503,
// Retry-After: 10) without a session read or a poll charge, never answered with the
// durable 404. The deletion gate's marker read is the only read.
func TestStatusPollGuardReadsNothing(t *testing.T) {
	hex := strings.TrimPrefix(sessionID, "bp_go_")
	for name, id := range map[string]string{
		"bad id and query": "bp_go_bad?surface_open=invalid",
		"b1 short":         "bp_go_" + hex[:63], "b1 long": sessionID + "0", "b1 upper": "bp_go_" + strings.ToUpper(hex),
		"b1 non-hex": "bp_go_" + hex[:63] + "g", "b2 over 128": "bp_go_" + strings.Repeat("a", 123),
		"c bp": "bp_" + hex, "c wal handoff": "bp_wh_x", "c legacy": "0b0c6c2e-4f39-4d55-9f43-7f3f6a3b2e10",
	} {
		p := &pollProbe{}
		w := p.serve(t, p.ports(sessionLookup{status: Status{JobID: sessionID}, found: true}, pollLimiter{}), markerReads{}, poll[:len(poll)-len("{job_id}")]+id)
		if w.Code != 503 || w.Body.String() != retrying || w.Header().Get("Retry-After") != "10" {
			t.Errorf("%s: %d %s %v", name, w.Code, w.Body, w.Header())
		}
		if p.reads != 1 || p.lookups != 0 || p.polls != 0 || p.polled != 0 {
			t.Errorf("%s: marker reads %d, lookups %d, polls %d, counted %d", name, p.reads, p.lookups, p.polls, p.polled)
		}
	}
}

func TestStatusPollAnswers(t *testing.T) {
	path := "/v2/sync-local-files/" + sessionID
	found := Status{JobID: sessionID, State: "queued", Files: 1, Segments: 1, Lane: "fresh", Poll: new(3000)}
	body, err := json.Marshal(found)
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		name               string
		lookup             sessionLookup
		limiter            pollLimiter
		gate               markerReads
		query              string
		status             int
		body, retry        string
		lookups, throttled int
	}{
		{name: "found", lookup: sessionLookup{status: found, found: true}, status: 200, body: string(body), lookups: 1},
		{name: "surface open", lookup: sessionLookup{status: found, found: true}, query: "?surface_open=true", status: 200, body: string(body), lookups: 1},
		{name: "absent or erased", lookup: sessionLookup{status: found}, status: 404, body: `{"detail":"Sync job not found"}`, lookups: 1},
		{name: "session read failed", lookup: sessionLookup{status: found, err: ErrUnavailable}, status: 503, body: retrying, retry: "10", lookups: 1},
		{name: "throttled", limiter: pollLimiter{refuse: true}, status: 429, body: `{"detail":"Sync job polling too frequent; retry later"}`, retry: "20", throttled: 1},
		{name: "counter down fails open", lookup: sessionLookup{status: found, found: true}, limiter: pollLimiter{err: errors.New("redis down")}, status: 200, body: string(body), lookups: 1},
		{name: "deletion pending", gate: markerReads{marker: apix.Marker{Exists: true, Status: "pending"}}, status: 403},
		{name: "marker unreadable", gate: markerReads{err: errors.New("firestore down")}, status: 503},
	} {
		p := &pollProbe{}
		w := p.serve(t, p.ports(tc.lookup, tc.limiter), tc.gate, path+tc.query)
		if w.Code != tc.status || tc.body != "" && w.Body.String() != tc.body || w.Header().Get("Retry-After") != tc.retry {
			t.Errorf("%s: %d %s %v", tc.name, w.Code, w.Body, w.Header())
		}
		counted := 0
		if tc.gate == (markerReads{}) {
			counted = 1
		}
		if p.reads != 1 || p.lookups != tc.lookups || p.polls != counted || p.polled != counted || p.throttled != tc.throttled {
			t.Errorf("%s: marker reads %d, lookups %d, polls %d, counted %d, throttled %d", tc.name, p.reads, p.lookups, p.polls, p.polled, p.throttled)
		}
	}
	p := &pollProbe{}
	if w := p.serve(t, p.ports(sessionLookup{}, pollLimiter{}), markerReads{}, path+"?surface_open=maybe"); w.Code != 422 || p.lookups+p.polls+p.polled != 0 {
		t.Errorf("surface_open: %d %s", w.Code, w.Body)
	}
}

func TestStatusPollUnitShape(t *testing.T) {
	if _, err := StatusPollUnit(Ports{Cache: unused{}}); err == nil {
		t.Fatal("built without a session lookup")
	}
	d := StatusPollDeclaration()
	if d.Name != StatusPollName || len(d.Routes) != 1 || d.Routes[0].Handle != nil {
		t.Fatalf("declaration %+v", d)
	}
	r := d.Routes[0]
	if r.Method != http.MethodGet || r.Pattern != poll || r.Policy.Effect != apix.EffectReadWithCache || r.Policy.AuthActivity != apix.AuthReadOnly ||
		r.Policy.Deletion != apix.GateEnforced || r.Policy.RateLimit != pollLimit() {
		t.Fatalf("route %+v", r)
	}
}
