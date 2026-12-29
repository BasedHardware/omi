package telemetry

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const (
	testUID = "uid-test-owner"
	testKey = "test-signing-key"
)

// recorder fills every port for the family's own tests. It records what was reached and
// returns what the test set; the adapters are tested against the emulators in their package.
type recorder struct {
	reached []string
	err     error

	batch      BatchResult
	batchSeen  rules.Batch
	days       map[string]rules.QueryDay
	actorsSeen []string
	roster     rules.Roster
	sealed     *rules.Day
	admission  FleetAdmission
	limiterErr error
	ingest     []IngestResult
	rejected   []rules.FleetReason
	accepted   []rules.FleetSummary
	homeRows   []int
	servedNil  int
	receipt    FeedbackReceipt
	refusal    *rules.FeedbackRefusal
	events     int
	ratingID   string
	created    bool
	optOuts    []string
	active     []rules.Announcement
	dismissed  map[string]bool
	found      bool
	allowSeen  bool
	one        rules.Announcement
	fieldsSeen map[string]any
	listKind   string
	listActive bool
	rule       NoticeRule
	ruleErr    error
}

func (r *recorder) note(name string) { r.reached = append(r.reached, name) }

func (r *recorder) Accept(_ context.Context, _ apix.Call, batch rules.Batch, _ time.Time) (BatchResult, error) {
	r.note("Batches.Accept")
	r.batchSeen = batch
	return r.batch, r.err
}

func (r *recorder) Days(context.Context, apix.Call, []string) (map[string]rules.QueryDay, error) {
	r.note("Aggregates.Days")
	return r.days, r.err
}

func (r *recorder) Roster(_ context.Context, _ apix.Call, actors []string) (rules.Roster, error) {
	r.note("Aggregates.Roster")
	r.actorsSeen = actors
	return r.roster, r.err
}

func (r *recorder) SealDay(context.Context, apix.Call, string, time.Time) (*rules.Day, error) {
	r.note("Operations.SealDay")
	return r.sealed, r.err
}

func (r *recorder) PurgeExpired(context.Context, apix.Call, time.Time) (Purged, error) {
	r.note("Operations.PurgeExpired")
	return Purged{Dedup: 2, Observations: 1}, r.err
}

func (r *recorder) Enroll(context.Context, apix.Call, rules.Enrollment, time.Time) error {
	r.note("Operations.Enroll")
	return r.err
}

func (r *recorder) Reserve(context.Context, apix.Call) (FleetAdmission, error) {
	r.note("FleetLimiter.Reserve")
	return r.admission, r.limiterErr
}

func (r *recorder) Ingest(result IngestResult)             { r.ingest = append(r.ingest, result) }
func (r *recorder) FleetRejected(reason rules.FleetReason) { r.rejected = append(r.rejected, reason) }
func (r *recorder) FleetAccepted(summary rules.FleetSummary, _ string) {
	r.accepted = append(r.accepted, summary)
}
func (r *recorder) HomeRows(_ string, rowCount int, _ time.Time) {
	r.homeRows = append(r.homeRows, rowCount)
}
func (r *recorder) ServedEmpty() { r.servedNil++ }

func (r *recorder) Submit(context.Context, apix.Call, rules.FeedbackRequest, rules.FeedbackClientHeaders, time.Time) (FeedbackReceipt, *rules.FeedbackRefusal, error) {
	r.note("Feedback.Submit")
	return r.receipt, r.refusal, r.err
}

func (r *recorder) FeedbackSubmitted(context.Context, apix.Call, FeedbackReceipt) { r.events++ }

func (r *recorder) Config(context.Context, apix.Call) rules.CSATConfig {
	r.note("CSAT.Config")
	return rules.DefaultCSATConfig()
}

func (r *recorder) Rate(context.Context, apix.Call, rules.CSATRatingRequest, time.Time) (string, bool, error) {
	r.note("CSAT.Rate")
	return r.ratingID, r.created, r.err
}

func (r *recorder) OptOut(_ context.Context, call apix.Call, _ time.Time) error {
	r.optOuts = append(r.optOuts, call.Tenant())
	return r.err
}

func (r *recorder) Changelogs(context.Context, apix.Call) ([]rules.Announcement, error) {
	r.note("Announcements.Changelogs")
	return r.active, r.err
}

func (r *recorder) Features(context.Context, apix.Call, string, string) ([]rules.Announcement, error) {
	r.note("Announcements.Features")
	return r.active, r.err
}

func (r *recorder) General(context.Context, apix.Call) ([]rules.Announcement, error) {
	r.note("Announcements.General")
	return r.active, r.err
}

func (r *recorder) Pending(context.Context, apix.Call) ([]rules.Announcement, map[string]bool, error) {
	r.note("Announcements.Pending")
	return r.active, r.dismissed, r.err
}

func (r *recorder) Dismiss(_ context.Context, _ apix.Call, _ string, _, allowMissing bool, _ time.Time) (bool, error) {
	r.note("Announcements.Dismiss")
	r.allowSeen = allowMissing
	return r.found || allowMissing, r.err
}

func (r *recorder) List(_ context.Context, _ apix.Call, kind string, activeOnly bool) ([]rules.Announcement, error) {
	r.note("AnnouncementAdmin.List")
	r.listKind, r.listActive = kind, activeOnly
	var out []rules.Announcement
	for _, a := range r.active {
		if kind != "" && a.Type != kind {
			continue
		}
		if activeOnly && !a.Active {
			continue
		}
		out = append(out, a)
	}
	return out, r.err
}

func (r *recorder) Get(context.Context, apix.Call, string) (rules.Announcement, bool, error) {
	r.note("AnnouncementAdmin.Get")
	return r.one, r.found, r.err
}

func (r *recorder) Create(context.Context, apix.Call, rules.Announcement) error {
	r.note("AnnouncementAdmin.Create")
	return r.err
}

func (r *recorder) Update(_ context.Context, _ apix.Call, _ string, fields map[string]any) (rules.Announcement, bool, error) {
	r.note("AnnouncementAdmin.Update")
	r.fieldsSeen = fields
	return r.one, r.found, r.err
}

func (r *recorder) Delete(context.Context, apix.Call, string, bool) (bool, error) {
	r.note("AnnouncementAdmin.Delete")
	return r.found, r.err
}

func (r *recorder) Rule(context.Context, apix.Call) (NoticeRule, error) { return r.rule, r.ruleErr }

func (r *recorder) ports() Ports {
	return Ports{
		Batches: r, Aggregates: r, Operations: r, FleetLimiter: r, Metrics: r, Feedback: r, ProductEvents: r,
		FeedbackActivity: func(context.Context, apix.Call, string, string, string) {},
		CSAT:             r, Preferences: r, Announcements: r, AnnouncementAdmin: r, Notices: r,
	}
}

func testNow() time.Time { return time.Date(2026, 12, 10, 12, 0, 30, 250_000_000, time.UTC) }

func newUnit(t *testing.T, r *recorder) apix.Unit {
	t.Helper()
	r.admission = FleetAdmission{Allowed: true}
	built, err := Unit(r.ports(), Config{UnsubscribeKey: []byte(testKey)}, clock.Fixed{T: testNow()})
	if err != nil {
		t.Fatalf("Unit: %v", err)
	}
	return built
}

// as returns value as a T, or T's zero value when it is not one.
func as[T any](value any) T {
	out, ok := value.(T)
	if !ok {
		var zero T
		return zero
	}
	return out
}

// request is one HTTP request as a route sees it.
type request struct {
	method, path string
	query        map[string][]string
	headers      map[string]string
	body         []byte
}

// response is what the shell would write: the status, the JSON or HTML body and headers.
type response struct {
	status int
	body   any
	header map[string]string
}

func match(routes []apix.Route, method, path string) (apix.Route, map[string]string, bool) {
	var fallback apix.Route
	var values map[string]string
	found := false
	for _, route := range routes {
		if route.Method != method {
			continue
		}
		if route.Pattern == path {
			return route, map[string]string{}, true
		}
		want, have := strings.Split(route.Pattern, "/"), strings.Split(path, "/")
		if len(want) != len(have) {
			continue
		}
		candidate := map[string]string{}
		ok := true
		for index, part := range want {
			switch {
			case strings.HasPrefix(part, "{"):
				candidate[strings.Trim(part, "{}")] = have[index]
			case part != have[index]:
				ok = false
			}
		}
		if ok && !found {
			fallback, values, found = route, candidate, true
		}
	}
	return fallback, values, found
}

// serve runs one request through the unit the way the shell would after authentication:
// the signed-token verifier first where the route has one, then the typed handler.
func serve(t *testing.T, built apix.Unit, req request) response {
	t.Helper()
	route, values, ok := match(built.Routes, req.method, req.path)
	if !ok {
		t.Fatalf("no route for %s %s", req.method, req.path)
	}
	in := apix.Input{
		Path:  func(name string) string { return values[name] },
		Query: func(name string) []string { return req.query[name] },
		Header: func(name string) string {
			for key, value := range req.headers {
				if strings.EqualFold(key, name) {
					return value
				}
			}
			return ""
		},
		Body: req.body,
	}
	principal := apix.Principal{Class: route.Policy.Auth[0]}
	switch route.Policy.Auth[0] {
	case apix.AuthFirebaseUser:
		principal.Tenant = testUID
	case apix.AuthSignedToken:
		verified, refused := route.Verify(in, testNow())
		if refused != nil {
			return refusedResponse(refused)
		}
		principal = verified
	case apix.AuthNone, apix.AuthAdminKey, apix.AuthAdminKeyUID, apix.AuthDevAPIKey, apix.AuthMCPKey, apix.AuthMCPOAuth,
		apix.AuthInternalOIDC, apix.AuthSupportCaller:
	}
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: principal, Unit: built.Name, Method: route.Method, Pattern: route.Pattern})
	out, err := route.Handle(t.Context(), call, in)
	if refused, ok := errors.AsType[*apix.Error](err); ok {
		return refusedResponse(refused)
	}
	if err != nil {
		t.Fatalf("%s %s: unclassified error %v", req.method, req.path, err)
	}
	status := out.Status
	if status == 0 {
		status = 200
	}
	body := out.Body
	if out.Raw != nil {
		body = string(out.Raw)
	}
	return response{status: status, body: body, header: out.Header}
}

func refusedResponse(refused *apix.Error) response {
	if refused.Raw != nil {
		return response{status: refused.Status, body: string(refused.Raw), header: refused.Header}
	}
	return response{status: refused.Status, body: map[string]any{"detail": refused.Detail}, header: refused.Header}
}

// plainJSON renders a value as JSON text with sorted keys, for comparison.
func plainJSON(t *testing.T, value any) string {
	t.Helper()
	raw, err := json.Marshal(value)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}
	var generic any
	if err = json.Unmarshal(raw, &generic); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	out, err := json.Marshal(generic)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}
	return string(out)
}

func fixedClock() clock.Clock { return clock.Fixed{T: testNow()} }
