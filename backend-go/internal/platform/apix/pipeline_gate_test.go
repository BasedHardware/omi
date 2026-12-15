package apix_test

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Reproduces enforce_account_deletion_http_access, backend/utils/other/endpoints.py:121-134,
// through the whole shell, for every recorded marker: allowed, the grace state, in progress,
// a finished wipe ("erased"), and malformed markers.
func TestGateMatchesPythonForEveryRecordedMarker(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	for _, tc := range v.Gate.Markers {
		t.Run(fmt.Sprintf("exists=%v status=%#v", tc.Marker.Exists, tc.Marker.Raw), func(t *testing.T) {
			t.Parallel()
			ran := false
			handler := func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
				ran = true
				return echo(ctx, call, in)
			}
			b := newBench(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), handler)))
			b.gate.set(testUID, apix.Marker{Exists: tc.Marker.Exists, Status: tc.Marker.Raw})
			got := b.do(t, request{method: "GET", path: "/v1/things/7", uid: testUID})
			if tc.Python.Status == 0 {
				if got.Code != http.StatusOK || !ran {
					t.Fatalf("Python allows; Go answered %d %s", got.Code, got.Body)
				}
				return
			}
			if got.Code != tc.Python.Status || !sameBody(t, got.Body.Bytes(), detailOf(tc.Python.Detail)) {
				t.Fatalf("Go answered %d %s, Python %d %v", got.Code, got.Body, tc.Python.Status, tc.Python.Detail)
			}
			if ran {
				t.Fatal("the handler ran for a deleting account")
			}
			if n := b.requests(t, "things", "/v1/things/{id}", "GET", "4xx", apix.ReasonAccountDeleting); n != 1 {
				t.Fatalf("account_deleting counted %v times", n)
			}
		})
	}
}

// Reproduces _account_deletion_status, endpoints.py:103-118: an unreadable marker is a
// retryable 503, never "allowed".
func TestGateUnreadableMarkerIs503AndTheHandlerDoesNotRun(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	ran := false
	handler := func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
		ran = true
		return apix.Output{}, nil
	}
	b := newBench(t, unitOf(route("POST", "/v1/things/{id}", userPolicy(), handler)))
	b.gate.err = errors.New("firestore unavailable")
	got := b.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID})
	if got.Code != v.Gate.Unreadable.Status || !sameBody(t, got.Body.Bytes(), detailOf(v.Gate.Unreadable.Detail)) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if ran {
		t.Fatal("the handler ran although the marker could not be read")
	}
	if n := b.requests(t, "things", "/v1/things/{id}", "POST", "5xx", apix.ReasonGateUnavailable); n != 1 {
		t.Fatalf("gate_unavailable counted %v times", n)
	}
}

// The status and restore routes stay reachable for a deleting account
// (backend/routers/account_deletion.py:77-90): a unit declares that as GateOpen.
func TestGateOpenRouteServesADeletingAccount(t *testing.T) {
	t.Parallel()
	policy := userPolicy()
	policy.Deletion, policy.DataDomain = apix.GateOpen, apix.DomainAuth
	b := newBench(t, unitOf(route("GET", "/v1/users/deletion-status", policy, echo)))
	b.gate.set(testUID, apix.Marker{Exists: true, Status: "pending_deletion"})
	got := b.do(t, request{method: "GET", path: "/v1/users/deletion-status", uid: testUID})
	if got.Code != http.StatusOK {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if b.gate.reads != 0 {
		t.Fatalf("an open route read the marker %d times", b.gate.reads)
	}
}

func TestGateDoesNotRunForARequestWithNoTenant(t *testing.T) {
	t.Parallel()
	b := newBench(t, unitOf(route("GET", "/v1/public", publicPolicy(), echo)))
	b.gate.err = errors.New("firestore unavailable")
	if got := b.do(t, request{method: "GET", path: "/v1/public"}); got.Code != http.StatusOK {
		t.Fatalf("a public route answered %d with the gate down", got.Code)
	}
	if b.gate.reads != 0 {
		t.Fatalf("a request with no tenant read the marker %d times", b.gate.reads)
	}
}

// The gate comes before the limiter, as Python's auth dependency runs before with_rate_limit
// (endpoints.py:836-838): a deleting account spends no rate slot.
func TestGateRunsBeforeTheLimiter(t *testing.T) {
	t.Parallel()
	policy := userPolicy()
	policy.RateLimit = apix.RateLimit{Name: "things:write", Subject: apix.SubjectUID, Max: 5, Window: time.Hour, Outage: apix.OutageAllow}
	b := newBench(t, unitOf(route("POST", "/v1/things/{id}", policy, echo)))
	b.gate.set(testUID, apix.Marker{Exists: true, Status: "in_progress"})
	if got := b.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID}); got.Code != http.StatusForbidden {
		t.Fatalf("got %d", got.Code)
	}
	if len(b.limiter.keys) != 0 {
		t.Fatalf("a refused account spent rate slots: %v", b.limiter.keys)
	}
}

// Contracts section 4: docstore.ErrOwnerDeleting from an adapter is the gate's response.
// This is the race "deletion starts between the gate read and the handler's write": the
// gate allowed, the store refused, and the shell answers from the marker as it reads now.
func TestErrOwnerDeletingFromAnAdapterIsTheGateResponse(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	cases := []struct {
		name string
		// during is what the handler does to the marker before its write is refused.
		during func(*stubGate)
		status int
		detail any
		reason apix.Reason
	}{
		{
			"the deletion started after the gate read",
			func(g *stubGate) { g.set(testUID, apix.Marker{Exists: true, Status: "in_progress"}) },
			403, map[string]any{"code": "account_deletion_in_progress", "status": "in_progress", "retryable": false}, apix.ReasonAccountDeleting,
		},
		{
			"the grace state started after the gate read",
			func(g *stubGate) { g.set(testUID, apix.Marker{Exists: true, Status: "pending_deletion"}) },
			403, map[string]any{"code": "account_pending_deletion", "status": "pending_deletion", "retryable": false}, apix.ReasonAccountDeleting,
		},
		{
			"the marker no longer blocks when re-read: the state is in flux, retry",
			func(*stubGate) {},
			v.Gate.Unreadable.Status, v.Gate.Unreadable.Detail, apix.ReasonGateUnavailable,
		},
		{
			"the marker cannot be re-read",
			func(g *stubGate) { g.mu.Lock(); g.err = errors.New("unavailable"); g.mu.Unlock() },
			v.Gate.Unreadable.Status, v.Gate.Unreadable.Detail, apix.ReasonGateUnavailable,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			var b *bench
			handler := func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
				tc.during(b.gate)
				return apix.Output{}, fmt.Errorf("save thing: %w", docstore.ErrOwnerDeleting)
			}
			b = newBench(t, unitOf(route("POST", "/v1/things/{id}", userPolicy(), handler)))
			got := b.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID})
			if got.Code != tc.status || !sameBody(t, got.Body.Bytes(), detailOf(tc.detail)) {
				t.Fatalf("got %d %s", got.Code, got.Body)
			}
			class := "4xx"
			if tc.status >= 500 {
				class = "5xx"
			}
			if n := b.requests(t, "things", "/v1/things/{id}", "POST", class, tc.reason); n != 1 {
				t.Fatalf("%s counted %v times", tc.reason, n)
			}
		})
	}
}

// Reproduces the ErasedAccountMutationRefused handler, backend/main.py:123-125.
func TestErrAccountErasedIs410(t *testing.T) {
	t.Parallel()
	handler := func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
		return apix.Output{}, fmt.Errorf("create user: %w", apix.ErrAccountErased)
	}
	b := newBench(t, unitOf(route("POST", "/v1/things/{id}", userPolicy(), handler)))
	got := b.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID})
	if got.Code != http.StatusGone || !sameBody(t, got.Body.Bytes(), detailOf("Account has been erased.")) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if n := b.requests(t, "things", "/v1/things/{id}", "POST", "4xx", apix.ReasonAccountErased); n != 1 {
		t.Fatalf("account_erased counted %v times", n)
	}
}

func TestJSONSyntaxBeforeDependenciesAndSchemaAfterGate(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, body, media      string
		raw, anonymous, outage bool
		status, reads          int
		location               string
	}{
		{name: "syntax", body: "{", status: 422},
		{name: "BOM", body: "\ufeff{}", status: 403, reads: 1},
		{name: "BOM and multibyte", body: "\ufeff" + `{"é":1,}`, anonymous: true, status: 422, location: `"loc":["body",7]`},
		{name: "multibyte EOF", body: `{"é":`, anonymous: true, status: 422, location: `"loc":["body",5]`},
		{name: "invalid UTF-8", body: "\"\xff\"", anonymous: true, status: 400},
		{name: "before auth", body: "{", media: "application/json", anonymous: true, status: 422},
		{name: "vendor", body: "{}{}", media: "Application/Problem+Json; charset=utf-8", outage: true, status: 422},
		{name: "whitespace", body: "  ", media: "application/json", status: 422},
		{name: "schema", body: "{}", status: 403, reads: 1},
		{name: "missing", status: 403, reads: 1},
		{name: "null", body: "null", status: 403, reads: 1},
		{name: "non JSON", body: "{", media: "text/plain", status: 403, reads: 1},
		{name: "raw", body: "{", media: "application/json", raw: true, status: 403, reads: 1},
		{name: "unavailable", body: "[]", outage: true, status: 503, reads: 1},
		{name: "bounded", body: strings.Repeat("{", 1025), status: 413},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			p := userPolicy()
			p.JSONBody = !tc.raw
			b := newBench(t, unitOf(route("POST", "/v1/things", p, func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
				t.Error("handler ran before refusal")
				return apix.Output{}, nil
			})))
			b.gate.set(testUID, apix.Marker{Exists: true, Status: "pending_deletion"})
			if tc.outage {
				b.gate.err = errors.New("unavailable")
			}
			req := request{method: "POST", path: "/v1/things", uid: testUID, body: tc.body, headers: map[string]string{"Content-Type": tc.media}}
			if tc.anonymous {
				req.uid = ""
			}
			got := b.do(t, req)
			if got.Code != tc.status || b.gate.reads != tc.reads {
				t.Fatalf("status %d, reads %d, body %s", got.Code, b.gate.reads, got.Body)
			}
			if tc.status == 422 && (!strings.Contains(got.Body.String(), `"type":"json_invalid"`) || !strings.Contains(got.Body.String(), tc.location)) {
				t.Fatal(got.Body)
			}
		})
	}
}
