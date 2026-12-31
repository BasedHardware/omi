package telemetry

import (
	"bytes"
	"errors"
	"os"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

// TestFleetContractCopiesMatchPython keeps the compiled-in fleet schema and registry byte
// for byte the files the Python backend validates with.
func TestFleetContractCopiesMatchPython(t *testing.T) {
	t.Parallel()
	for name, embedded := range map[string][]byte{"fleet_schema.json": fleetSchemaJSON, "fleet_registry.json": fleetRegistryJSON} {
		python, err := os.ReadFile("../../../../backend/telemetry/" + name)
		if err != nil {
			t.Fatalf("read Python %s: %v", name, err)
		}
		if !bytes.Equal(python, embedded) {
			t.Errorf("contract/%s differs from backend/telemetry/%s: copy the Python file again", name, name)
		}
	}
}

// TestEveryRouteStatesAFullPolicy checks the route table as a value: 22 distinct routes,
// each with every policy field set, a verifier exactly on the signed-token route, the
// deletion gate enforced exactly where the principal is an app user, and no credential
// header in a handler's header list.
func TestEveryRouteStatesAFullPolicy(t *testing.T) {
	t.Parallel()
	built := newUnit(t, &recorder{})
	if len(built.Routes) != 22 {
		t.Fatalf("routes: got %d, want 22", len(built.Routes))
	}
	seen := map[string]bool{}
	for _, route := range built.Routes {
		key := route.Method + " " + route.Pattern
		if seen[key] {
			t.Errorf("%s: declared twice", key)
		}
		seen[key] = true
		p := route.Policy
		if len(p.Auth) == 0 || p.Deletion == "" || p.RateLimit.Name == "" || p.Timeout == "" || p.MaxBodyBytes == 0 ||
			p.Surface == "" || p.DataDomain == "" || route.Handle == nil {
			t.Errorf("%s: policy is not stated in full: %+v", key, p)
		}
		signed := slices.Contains(p.Auth, apix.AuthSignedToken)
		if signed != (route.Verify != nil) {
			t.Errorf("%s: a verifier belongs to a signed-token route and only to one", key)
		}
		if key == "POST /v1/mobile/feedback" &&
			(!slices.Contains(p.Auth, apix.AuthFirebaseUser) || !slices.Contains(p.Auth, apix.AuthAdminKeyUID)) {
			t.Errorf("%s: want both user authentication classes, got %v", key, p.Auth)
		}
		user := slices.Contains(p.Auth, apix.AuthFirebaseUser)
		if user != (p.Deletion == apix.GateEnforced) {
			t.Errorf("%s: the deletion gate is enforced exactly for app-user routes", key)
		}
		for _, header := range p.Headers {
			if header == "Authorization" || header == "X-Admin-Key" || header == "secret-key" {
				t.Errorf("%s: lists the credential header %s", key, header)
			}
		}
	}
}

// TestReasonsAreClosedAndNotTheShells checks that the unit's reasons are distinct and that
// none reuses a name the shell reserves.
func TestReasonsAreClosedAndNotTheShells(t *testing.T) {
	t.Parallel()
	seen := map[string]bool{}
	for _, reason := range Reasons() {
		if seen[string(reason)] || slices.Contains(apix.ShellReasons(), reason) {
			t.Errorf("reason %q is repeated or is one of the shell's", reason)
		}
		seen[string(reason)] = true
	}
	if _, err := Unit(Ports{}, Config{}, fixedClock()); err == nil {
		t.Error("a unit with no ports was built")
	}
}

func batchBody(t *testing.T) []byte {
	t.Helper()
	raw, err := os.ReadFile("testdata/batch.json")
	if err != nil {
		t.Fatalf("read batch: %v", err)
	}
	return raw
}

// TestBatchOutcomesMapToTheContractResponses drives the batch route with each outcome the
// store port can report and checks the status, the contract body, the Retry-After header
// and the ingest counter result. An error the unit does not know is returned as it is, so
// the shell can answer an owner being deleted with the gate's response.
func TestBatchOutcomesMapToTheContractResponses(t *testing.T) {
	t.Parallel()
	unknown := errors.New("owner is being deleted")
	cases := []struct {
		name   string
		result BatchResult
		err    error
		status int
		code   string
		retry  string
		ingest IngestResult
	}{
		{name: "accepted", result: BatchResult{Accepted: 1}, status: 200, ingest: IngestAccepted},
		{name: "conflict", result: BatchResult{Conflict: true}, status: 409, code: "telemetry_conflict", ingest: IngestConflict},
		{
			name: "rate limited", status: 429, code: "telemetry_rate_limited", retry: "17", ingest: IngestRateLimited,
			err: &rules.ContractError{Status: 429, Code: "telemetry_rate_limited", Message: "per-owner batch rate limit exceeded", RetryAfter: 17},
		},
		{name: "store fault", err: ErrUnavailable, status: 503, code: "telemetry_unavailable", ingest: IngestUnavailable},
	}
	for _, c := range cases {
		ports := &recorder{batch: c.result, err: c.err}
		got := serve(t, newUnit(t, ports), request{method: "POST", path: "/v1/telemetry/client/batches", body: batchBody(t)})
		if got.status != c.status || got.header["Retry-After"] != c.retry || !slices.Equal(ports.ingest, []IngestResult{c.ingest}) {
			t.Errorf("%s: status %d, Retry-After %q, ingest %v", c.name, got.status, got.header["Retry-After"], ports.ingest)
		}
		if c.code != "" && !bytes.Contains([]byte(plainJSON(t, got.body)), []byte(`"code":"`+c.code+`"`)) {
			t.Errorf("%s: body %s does not carry code %s", c.name, plainJSON(t, got.body), c.code)
		}
		if len(ports.batchSeen.Observations) != 1 {
			t.Errorf("%s: the port saw %d observations, want the validated batch", c.name, len(ports.batchSeen.Observations))
		}
	}
	built := newUnit(t, &recorder{err: unknown})
	route, _, _ := match(built.Routes, "POST", "/v1/telemetry/client/batches")
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: testUID}})
	if _, err := route.Handle(t.Context(), call, apix.Input{Body: batchBody(t), Header: func(string) string { return "" }}); !errors.Is(err, unknown) {
		t.Errorf("an unknown store error was not returned unchanged: %v", err)
	}
}

// TestFleetSpendsTheRateSlotBeforeReadingTheBody keeps Python's order: the limiter answers
// first, so a refused caller gets 429 (or 503 with Retry-After 60 when the limiter is
// down) whatever the body is, and every refusal counts its reason once.
func TestFleetSpendsTheRateSlotBeforeReadingTheBody(t *testing.T) {
	t.Parallel()
	send := func(ports *recorder, admission FleetAdmission, limiterErr error) response {
		built := newUnit(t, ports)
		ports.admission, ports.limiterErr = admission, limiterErr
		return serve(t, built, request{method: "POST", path: "/v1/telemetry/fleet", body: []byte("{")})
	}
	limited := &recorder{}
	if got := send(limited, FleetAdmission{RetryAfter: 0}, nil); got.status != 429 || got.header["Retry-After"] != "1" ||
		!slices.Equal(limited.rejected, []rules.FleetReason{rules.FleetRateLimited}) {
		t.Errorf("limited: status %d, header %v, rejected %v", got.status, got.header, limited.rejected)
	}
	down := &recorder{}
	if got := send(down, FleetAdmission{}, ErrUnavailable); got.status != 503 || got.header["Retry-After"] != "60" ||
		!slices.Equal(down.rejected, []rules.FleetReason{rules.FleetLimiterUnavailable}) {
		t.Errorf("limiter down: status %d, header %v, rejected %v", got.status, got.header, down.rejected)
	}
	admitted := &recorder{}
	if got := send(admitted, FleetAdmission{Allowed: true}, nil); got.status != 422 ||
		!slices.Equal(admitted.rejected, []rules.FleetReason{rules.FleetInvalidSchema}) || len(admitted.accepted) != 0 {
		t.Errorf("admitted with a bad body: status %d, rejected %v", got.status, admitted.rejected)
	}
}

// TestAggregatesReadTheRosterForTheActorsOfTheRows is departure T3: the roster is asked for
// exactly the distinct actors of the voice rows in the window, nothing process-local.
func TestAggregatesReadTheRosterForTheActorsOfTheRows(t *testing.T) {
	t.Parallel()
	voice := map[string]*rules.VoiceRow{
		"a": {Day: "2026-12-10", Channel: "beta", ActorID: "uid-test-b", Count: 1},
		"b": {Day: "2026-12-10", Channel: "beta", ActorID: "uid-test-a", Count: 2},
		"c": {Day: "2026-12-10", Channel: "beta", ActorID: "uid-test-a", Count: 3},
	}
	ports := &recorder{
		days:   map[string]rules.QueryDay{"2026-12-10": {Summary: &rules.Day{Day: "2026-12-10"}, Voice: voice}},
		roster: rules.Roster{Seeded: true, ChannelOf: map[string]string{"uid-test-a": "beta", "uid-test-b": "beta"}},
	}
	got := serve(t, newUnit(t, ports), request{
		method: "GET", path: "/v1/telemetry/client/aggregates", query: map[string][]string{"days": {"1"}, "channel": {"all"}},
	})
	if got.status != 200 || !slices.Equal(ports.actorsSeen, []string{"uid-test-a", "uid-test-b"}) {
		t.Fatalf("status %d, roster asked for %v, want the two actors of the rows", got.status, ports.actorsSeen)
	}
}

func liveAnnouncement(id string) rules.Announcement {
	return rules.Announcement{
		ID: id, Type: rules.AnnouncementGeneral, CreatedAt: testNow().Add(-3600e9), Active: true,
		Targeting: &rules.Targeting{Trigger: rules.TriggerImmediate}, Content: map[string]any{"title": id},
	}
}

func pendingRequest() request {
	return request{method: "GET", path: "/v1/announcements/pending", query: map[string][]string{
		"app_version": {"1.0.5"}, "platform": {"ios"}, "trigger": {"app_launch"},
	}}
}

// TestPendingAnnouncementsCountAStoreFaultServedEmpty is departure T8: a store fault is
// answered 200 with an empty list, as Python does, and is counted. With the store up, the
// maintenance notice comes first when the rule admits the caller, and is left out once
// dismissed or when the rule cannot be read.
func TestPendingAnnouncementsCountAStoreFaultServedEmpty(t *testing.T) {
	t.Parallel()
	faulty := &recorder{err: ErrUnavailable}
	if got := serve(t, newUnit(t, faulty), pendingRequest()); got.status != 200 || plainJSON(t, got.body) != "[]" || faulty.servedNil != 1 {
		t.Fatalf("store fault: status %d, body %s, counted %d", got.status, plainJSON(t, got.body), faulty.servedNil)
	}
	const payload = `{"id":"maintenance-test","title":"t","body":"b","show_until":"2026-12-31T00:00:00Z"}`
	ids := func(ports *recorder) []string {
		got := serve(t, newUnit(t, ports), pendingRequest())
		items := as[[]map[string]any](got.body)
		var out []string
		for _, item := range items {
			id := as[string](item["id"])
			out = append(out, id)
		}
		return out
	}
	if got := ids(&recorder{active: []rules.Announcement{liveAnnouncement("a-1")}}); !slices.Equal(got, []string{"a-1"}) {
		t.Errorf("no rule: got %v", got)
	}
	admitted := &recorder{active: []rules.Announcement{liveAnnouncement("a-1")}, rule: NoticeRule{Admits: true, Payload: payload}}
	if got := ids(admitted); !slices.Equal(got, []string{"maintenance-test", "a-1"}) {
		t.Errorf("rule admits: got %v, want the notice first", got)
	}
	// With no payload the rule means the default notice, whose stop has passed.
	if got := ids(&recorder{rule: NoticeRule{Admits: true}}); len(got) != 0 {
		t.Errorf("expired default notice: got %v", got)
	}
	dismissed := &recorder{rule: NoticeRule{Admits: true, Payload: payload}, dismissed: map[string]bool{"maintenance-test": true}}
	if got := ids(dismissed); len(got) != 0 {
		t.Errorf("dismissed notice: got %v", got)
	}
	unreadable := &recorder{rule: NoticeRule{Admits: true, Payload: payload}, ruleErr: ErrUnavailable}
	if got := ids(unreadable); len(got) != 0 {
		t.Errorf("unreadable rule: got %v", got)
	}
}

func TestHistoryNoticeWithoutRuleDoesNotWriteADismissal(t *testing.T) {
	t.Parallel()
	ports := &recorder{found: true}
	got := serve(t, newUnit(t, ports), request{method: "POST", path: "/v1/announcements/free-history-notice-v1/dismiss", body: []byte(`{}`)})
	if got.status != 200 || got.body != (actionBody{Success: false, Message: "Announcement dismissed"}) || slices.Contains(ports.reached, "Announcements.Dismiss") {
		t.Fatalf("notice: %+v, calls %v", got, ports.reached)
	}
}

// TestDismissNeedsAnAnnouncementOrANoticeID checks the dismiss route: an id with no
// document is 404 unless it is a maintenance-notice id, and a store fault is a declared 503.
func TestDismissNeedsAnAnnouncementOrANoticeID(t *testing.T) {
	t.Parallel()
	dismiss := func(ports *recorder, id string) int {
		return serve(t, newUnit(t, ports), request{
			method: "POST", path: "/v1/announcements/" + id + "/dismiss", body: []byte(`{"cta_clicked":true}`),
		}).status
	}
	if got := dismiss(&recorder{}, "a-unknown"); got != 404 {
		t.Errorf("unknown id: got %d, want 404", got)
	}
	if got := dismiss(&recorder{found: true}, "a-1"); got != 200 {
		t.Errorf("known id: got %d, want 200", got)
	}
	notice := &recorder{}
	if got := dismiss(notice, rules.DefaultNotice().ID); got != 200 || !notice.allowSeen {
		t.Errorf("notice id: got %d (allowed %v), want 200", got, notice.allowSeen)
	}
	if got := dismiss(&recorder{err: ErrUnavailable}, "a-1"); got != 503 {
		t.Errorf("store fault: got %d, want 503", got)
	}
}

// TestAdminUpdateAnswersMissingBeforeEmpty keeps Python's order for the update route and
// checks the outcomes of create and delete.
func TestAdminUpdateAnswersMissingBeforeEmpty(t *testing.T) {
	t.Parallel()
	send := func(ports *recorder, method, path, body string) response {
		return serve(t, newUnit(t, ports), request{method: method, path: path, body: []byte(body)})
	}
	if got := send(&recorder{}, "PUT", "/v1/announcements/a-1", `{}`); got.status != 404 {
		t.Errorf("empty update of a missing announcement: got %d, want 404", got.status)
	}
	if got := send(&recorder{found: true}, "PUT", "/v1/announcements/a-1", `{}`); got.status != 400 {
		t.Errorf("empty update of an existing announcement: got %d, want 400", got.status)
	}
	updated := &recorder{found: true, one: liveAnnouncement("a-1")}
	if got := send(updated, "PUT", "/v1/announcements/a-1", `{"active":false}`); got.status != 200 || updated.fieldsSeen["active"] != false {
		t.Errorf("update: got %d with fields %v", got.status, updated.fieldsSeen)
	}
	create := `{"id":"a-1","type":"changelog","content":{"title":"t"}}`
	if got := send(&recorder{err: ErrExists}, "POST", "/v1/announcements", create); got.status != 409 ||
		plainJSON(t, got.body) != `{"detail":"Announcement with ID 'a-1' already exists"}` {
		t.Errorf("duplicate create: got %d %s", got.status, plainJSON(t, got.body))
	}
	if got := send(&recorder{}, "POST", "/v1/announcements", create); got.status != 200 {
		t.Errorf("create: got %d", got.status)
	}
	if got := send(&recorder{found: true}, "DELETE", "/v1/announcements/a-1", ""); got.status != 200 ||
		plainJSON(t, got.body) != `{"message":"Announcement deactivated","success":true}` {
		t.Errorf("soft delete: got %d %s", got.status, plainJSON(t, got.body))
	}
	if got := send(&recorder{}, "DELETE", "/v1/announcements/a-1", ""); got.status != 404 {
		t.Errorf("delete of a missing announcement: got %d", got.status)
	}
}

// TestAdminListReadsAnnouncementTypeAndFilters checks the admin list route reads the query
// key the backend declares (announcement_type, not type) and returns only the matching
// announcements.
func TestAdminListReadsAnnouncementTypeAndFilters(t *testing.T) {
	t.Parallel()
	changelog := liveAnnouncement("a-changelog")
	changelog.Type = rules.AnnouncementChangelog
	feature := liveAnnouncement("a-feature")
	feature.Type = rules.AnnouncementFeature
	inactive := liveAnnouncement("a-inactive")
	inactive.Type = rules.AnnouncementChangelog
	inactive.Active = false
	ports := &recorder{active: []rules.Announcement{changelog, feature, inactive}}
	got := serve(t, newUnit(t, ports), request{
		method: "GET", path: "/v1/announcements/all",
		query: map[string][]string{"announcement_type": {"changelog"}, "active_only": {"true"}},
	})
	items := as[[]map[string]any](got.body)
	var ids []string
	for _, item := range items {
		ids = append(ids, as[string](item["id"]))
	}
	if got.status != 200 || ports.listKind != rules.AnnouncementChangelog || !ports.listActive ||
		!slices.Equal(ids, []string{"a-changelog"}) {
		t.Fatalf("status %d, kind %q, active_only %v, ids %v; want only the active changelog",
			got.status, ports.listKind, ports.listActive, ids)
	}
	// A type sent under the wrong key is ignored, so nothing is filtered out: a regression
	// guard on the boundary the admin route has to spell correctly.
	wrongKey := &recorder{active: []rules.Announcement{changelog, feature}}
	got = serve(t, newUnit(t, wrongKey), request{
		method: "GET", path: "/v1/announcements/all",
		query: map[string][]string{"type": {"changelog"}},
	})
	if got.status != 200 || wrongKey.listKind != "" || len(as[[]map[string]any](got.body)) != 2 {
		t.Fatalf("type key: status %d, kind %q, body %s; want the unfiltered list", got.status, wrongKey.listKind, plainJSON(t, got.body))
	}
}

// TestFeedbackAndCSATOutcomesMapToPythonResponses checks the write routes' answers: 201 on
// creation with one product event, 201 without an event on an identical repeat, the named
// refusals, and for CSAT a 409 that carries the standing rating in the receipt's shape.
func TestFeedbackAndCSATOutcomesMapToPythonResponses(t *testing.T) {
	t.Parallel()
	body := []byte(`{"feedback_id":"fb-1","kind":"summary_helpfulness","target_id":"conv-1","value":1}`)
	feedback := func(ports *recorder) response {
		return serve(t, newUnit(t, ports), request{method: "POST", path: "/v1/mobile/feedback", body: body})
	}
	receipt := FeedbackReceipt{EventID: "mobile-feedback-x", Created: true, Record: rules.FeedbackRecord{FeedbackID: "fb-1"}}
	created := &recorder{receipt: receipt}
	want := `{"created":true,"event_id":"mobile-feedback-x","feedback_id":"fb-1","persisted":true,"schema_version":"mobile_feedback_receipt.v1"}`
	if got := feedback(created); got.status != 201 || created.events != 1 || plainJSON(t, got.body) != want {
		t.Errorf("created: status %d, events %d, body %s", got.status, created.events, plainJSON(t, got.body))
	}
	receipt.Created = false
	repeat := &recorder{receipt: receipt}
	if got := feedback(repeat); got.status != 201 || repeat.events != 0 {
		t.Errorf("repeat: status %d, events %d", got.status, repeat.events)
	}
	refusals := map[int]*recorder{
		404: {refusal: &rules.FeedbackRefusal{Status: 404, Detail: "Conversation not found"}},
		409: {err: ErrConflict}, 503: {err: ErrUnavailable},
	}
	for status, ports := range refusals {
		if got := feedback(ports); got.status != status || ports.events != 0 {
			t.Errorf("want %d: got %d with %d events", status, got.status, ports.events)
		}
	}
	rate := func(ports *recorder) response {
		return serve(t, newUnit(t, ports), request{method: "POST", path: "/v1/csat/ratings", body: []byte(`{"platform":"macos","score":4}`)})
	}
	if got := rate(&recorder{ratingID: "macos_uid", created: true}); got.status != 201 || plainJSON(t, got.body) != `{"created":true,"id":"macos_uid"}` {
		t.Errorf("rating: %d %s", got.status, plainJSON(t, got.body))
	}
	if got := rate(&recorder{ratingID: "macos_uid"}); got.status != 409 || plainJSON(t, got.body) != `{"created":false,"id":"macos_uid"}` {
		t.Errorf("repeat rating: %d %s", got.status, plainJSON(t, got.body))
	}
	if got := rate(&recorder{err: ErrUnavailable}); got.status != 500 {
		t.Errorf("rating store fault: %d", got.status)
	}
	faulty := &recorder{err: ErrUnavailable}
	token := MintUnsubscribeToken([]byte(testKey), testUID)
	got := serve(t, newUnit(t, faulty), request{method: "POST", path: "/email/unsubscribe", query: map[string][]string{"token": {token}}})
	if got.status != 400 || got.body != unsubscribeErrorPage {
		t.Errorf("unsubscribe write fault: got %d, want the neutral page", got.status)
	}
}

// TestBatchBodyWithANonJSONLiteralIsNotJSON is departure T9: a batch body that carries NaN
// or Infinity, which json.loads admits and Python then refuses field by field, is refused
// as a body that is not JSON, with the same status and code, and never reaches the store.
func TestBatchBodyWithANonJSONLiteralIsNotJSON(t *testing.T) {
	t.Parallel()
	for _, literal := range []string{"NaN", "Infinity", "-Infinity"} {
		ports := &recorder{}
		body := bytes.Replace(batchBody(t), []byte("1200"), []byte(literal), 1)
		if !bytes.Contains(body, []byte(literal)) {
			t.Fatalf("the fixture no longer has the latency to replace")
		}
		got := serve(t, newUnit(t, ports), request{method: "POST", path: "/v1/telemetry/client/batches", body: body})
		want := `{"detail":{"code":"telemetry_invalid","message":"request body is not valid JSON"}}`
		if got.status != 422 || plainJSON(t, got.body) != want || !slices.Equal(ports.ingest, []IngestResult{IngestInvalid}) {
			t.Errorf("%s: status %d, body %s, ingest %v", literal, got.status, plainJSON(t, got.body), ports.ingest)
		}
		if len(ports.batchSeen.Observations) != 0 {
			t.Errorf("%s: the store saw the batch", literal)
		}
	}
}
