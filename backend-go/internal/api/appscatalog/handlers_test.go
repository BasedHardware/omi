package appscatalog_test

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

const (
	viewer   = "uid-test-viewer"
	creator  = "uid-test-owner"
	stranger = "uid-test-stranger"
)

// ports is a scripted stand-in for the unit's ports that records which were asked.
type ports struct {
	public, popular, own []map[string]any
	byID                 map[string]map[string]any
	installs             map[string]int64
	reviews              map[string][]rules.ReviewEntry
	enabled              []string
	grant                appscatalog.TesterGrant
	deleting             map[string]bool
	paid                 bool
	usage                appscatalog.Usage
	err, usageErr        error
	log                  []string
}

func build(t *testing.T, records []map[string]any) []appscatalog.App {
	t.Helper()
	apps := make([]appscatalog.App, 0, len(records))
	for _, record := range records {
		app, ok := appscatalog.BuildApp(record)
		if !ok {
			t.Fatalf("fixture %v is not a valid app", record["id"])
		}
		apps = append(apps, app)
	}
	return apps
}

type bench struct {
	t *testing.T
	*ports
}

func (b bench) snapshot(records []map[string]any, withReviews bool) appscatalog.Snapshot {
	snapshot := appscatalog.Snapshot{Apps: build(b.t, records), Installs: map[string]int64{}, Age: 7 * time.Second}
	if withReviews {
		snapshot.Ratings = map[string]appscatalog.Rating{}
	}
	for _, app := range snapshot.Apps {
		snapshot.Installs[app.ID] = b.installs[app.ID]
		if withReviews {
			average, count := rules.Rating(b.reviews[app.ID])
			snapshot.Ratings[app.ID] = appscatalog.Rating{Average: average, Count: count}
		}
	}
	return snapshot
}

func (b bench) Public(_ context.Context, _ apix.Call, withReviews bool) (appscatalog.Snapshot, error) {
	b.log = append(b.log, "public")
	return b.snapshot(b.public, withReviews), b.err
}

func (b bench) Popular(context.Context, apix.Call) (appscatalog.Snapshot, error) {
	return b.snapshot(b.popular, true), b.err
}

func (b bench) ByID(_ context.Context, _ apix.Call, id string) (appscatalog.App, bool, error) {
	record, found := b.byID[id]
	if !found {
		return appscatalog.App{}, false, b.err
	}
	app, ok := appscatalog.BuildApp(record)
	return app, ok, b.err
}

func (b bench) ByIDs(_ context.Context, _ apix.Call, ids []string) ([]appscatalog.App, error) {
	var records []map[string]any
	for _, id := range slices.Sorted(slices.Values(ids)) {
		if record, found := b.byID[id]; found {
			records = append(records, record)
		}
	}
	return build(b.t, records), b.err
}

func (b bench) Enabled(context.Context, apix.Call) ([]string, error) { return b.enabled, b.err }

func (b bench) OwnApps(context.Context, apix.Call) ([]appscatalog.App, error) {
	return build(b.t, b.own), b.err
}

func (b bench) Tester(context.Context, apix.Call) (appscatalog.TesterGrant, error) {
	b.log = append(b.log, "tester")
	return b.grant, b.err
}

func (b bench) Paid(context.Context, apix.Call, string) (bool, error) { return b.paid, b.err }

func (b bench) Installs(_ context.Context, _ apix.Call, ids []string) (map[string]int64, error) {
	b.log = append(b.log, "installs:"+strings.Join(ids, ","))
	out := map[string]int64{}
	for _, id := range ids {
		out[id] = b.installs[id]
	}
	return out, b.err
}

func (b bench) Reviews(_ context.Context, _ apix.Call, ids []string) (map[string][]rules.ReviewEntry, error) {
	out := map[string][]rules.ReviewEntry{}
	for _, id := range ids {
		out[id] = b.reviews[id]
	}
	return out, b.err
}

func (b bench) Usage(context.Context, apix.Call, string) (appscatalog.Usage, error) {
	return b.usage, b.usageErr
}

func (b bench) Deleting(_ context.Context, _ apix.Call, uids []string) (map[string]bool, error) {
	out := map[string]bool{}
	for _, uid := range uids {
		out[uid] = b.deleting[uid]
	}
	return out, b.err
}

func open(t *testing.T) bench {
	t.Helper()
	return bench{t: t, ports: &ports{byID: map[string]map[string]any{}, installs: map[string]int64{}, reviews: map[string][]rules.ReviewEntry{}}}
}

type request struct {
	pattern string
	as      string
	path    map[string]string
	query   map[string]string
	headers map[string]string
	config  appscatalog.Config
}

// do calls one route and returns its output with the body as JSON text.
func (b bench) do(r request) (apix.Output, string, error) {
	b.t.Helper()
	unit := appscatalog.Unit(appscatalog.Ports{Catalog: b, Viewer: b, Signals: b, Creators: b, Config: r.config})
	in := apix.Input{
		Path: func(name string) string { return r.path[name] },
		Query: func(name string) []string {
			if value, present := r.query[name]; present {
				return []string{value}
			}
			return nil
		},
		Header: func(name string) string { return r.headers[name] },
	}
	for _, route := range unit.Routes {
		if route.Pattern != r.pattern {
			continue
		}
		out, err := route.Handle(b.t.Context(), apitest.CallForTest(b.t, r.as), in)
		var raw strings.Builder
		encoder := json.NewEncoder(&raw)
		encoder.SetEscapeHTML(false)
		if marshalErr := encoder.Encode(out.Body); marshalErr != nil {
			b.t.Fatal(marshalErr)
		}
		return out, strings.TrimSuffix(raw.String(), "\n"), err
	}
	b.t.Fatalf("no route %s", r.pattern)
	return apix.Output{}, "", nil
}

// ids returns the app ids in a JSON list or in the data of a page, in order.
func listedIDs(t *testing.T, body string) []string {
	t.Helper()
	var list []struct {
		ID string `json:"id"`
	}
	if err := json.Unmarshal([]byte(body), &list); err != nil {
		var paged struct {
			Data []struct {
				ID string `json:"id"`
			} `json:"data"`
		}
		if pagedErr := json.Unmarshal([]byte(body), &paged); pagedErr != nil {
			t.Fatalf("body is neither a list nor a page: %s", body)
		}
		list = paged.Data
	}
	out := make([]string, 0, len(list))
	for _, item := range list {
		out = append(out, item.ID)
	}
	return out
}

func refusalOf(t *testing.T, err error) *apix.Error {
	t.Helper()
	var refusal *apix.Error
	if !errors.As(err, &refusal) {
		t.Fatalf("want an *apix.Error, got %v", err)
	}
	return refusal
}

func owned(by string) func(map[string]any) { return func(f map[string]any) { f["uid"] = by } }

func private(by string) func(map[string]any) {
	return func(f map[string]any) { f["uid"], f["private"], f["approved"] = by, true, false }
}

func TestCatalogGroupsThePublicSetAndWritesPythonsNumberForms(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.public = []map[string]any{stored("chat-app", nil), stored("summary", func(f map[string]any) { f["capabilities"] = []any{"memories"} })}
	b.installs["chat-app"] = 12
	out, body, err := b.do(request{pattern: "/v2/apps"})
	if err != nil {
		t.Fatal(err)
	}
	want := `{"data":[],"pagination":null,"capability":null,"category":null,"groups":[` +
		`{"capability":{"title":"Chat Assistants","id":"chat"},"category":null,"data":[{"id":"chat-app","name":"App chat-app",` +
		`"description":"About chat-app","image":"https://img.example.test/chat-app.png","category":"other","author":"Author",` +
		`"capabilities":["chat"],"approved":true,"status":"approved","private":false,"installs":12,"rating_avg":0.0,` +
		`"rating_count":0,"external_integration":null,"is_paid":false,"price":0.0,"enabled":false}],` +
		`"pagination":{"total":1,"count":1,"offset":0,"limit":20,"hasNext":false,"hasPrevious":false,` +
		`"links":{"next":null,"previous":null}},"count":null},`
	if !strings.HasPrefix(body, want) || !strings.Contains(body, `"meta":{"capabilities":[{"title":"Featured","id":"popular"}`) ||
		!strings.HasSuffix(body, `"groupCount":2,"limit":20,"offset":0,"totalApps":null}}`) {
		t.Fatalf("body = %s", body)
	}
	if out.Header["X-Omi-Catalog-Age"] != "7" {
		t.Fatalf("the snapshot's age is reported: %v", out.Header)
	}
}

func TestCatalogDecidesAgainOnEveryCachedRecord(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.deleting = map[string]bool{"uid-test-leaving": true}
	b.public = []map[string]any{
		stored("ok", nil), stored("now-private", func(f map[string]any) { f["private"] = true }),
		stored("unapproved", func(f map[string]any) { f["approved"] = false }),
		stored("disabled", func(f map[string]any) { f["disabled"] = true }),
		stored("persona", func(f map[string]any) { f["capabilities"] = []any{"persona", "chat"} }),
		stored("orphaned", owned("uid-test-leaving")),
	}
	_, body, err := b.do(request{pattern: "/v2/apps", query: map[string]string{"capability": "chat"}})
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"ok"}) {
		t.Fatalf("only the approved public app is listed: %s, %v", body, err)
	}
	_, body, err = b.do(request{pattern: "/v1/approved-apps"})
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"ok"}) {
		t.Fatalf("approved-apps lists the same set: %s, %v", body, err)
	}
}

func TestCatalogPagesOneCategoryWithLinks(t *testing.T) {
	t.Parallel()
	b := open(t)
	for _, id := range []string{"a", "b", "c"} {
		b.public = append(b.public, stored(id, func(f map[string]any) { f["category"] = "financial" }))
	}
	_, body, err := b.do(request{pattern: "/v2/apps", query: map[string]string{"category": "financial", "limit": "1", "offset": "1"}})
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"b"}) ||
		!strings.Contains(body, `"category":{"title":"Financial","id":"financial"}`) ||
		!strings.Contains(body, `"links":{"next":"/v2/apps?category=financial&offset=2&limit=1","previous":"/v2/apps?category=financial&offset=0&limit=1"}`) {
		t.Fatalf("body = %s, %v", body, err)
	}
}

func TestGroupedListsACapabilityByMasterCategory(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.public = []map[string]any{
		stored("clone", func(f map[string]any) { f["category"] = "personality-emulation" }),
		stored("game", func(f map[string]any) { f["category"] = "entertainment-and-fun" }),
	}
	_, body, err := b.do(request{pattern: "/v2/apps/capability/{capability_id}/grouped", path: map[string]string{"capability_id": "chat"}})
	if err != nil || !strings.Contains(body, `"category":{"title":"Personality Clones","id":"personality-clone"}`) ||
		!strings.Contains(body, `"count":1`) || !strings.Contains(body, `"meta":{"capabilities":[],"groupCount":2,"limit":null,"offset":null,"totalApps":2}`) ||
		!strings.Contains(body, `"rating_avg":null`) {
		t.Fatalf("body = %s, %v", body, err)
	}
}

func TestMineShowsOwnPrivateAndGrantedAppsAndMarksEnabled(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.public = []map[string]any{stored("public", nil)}
	b.own = []map[string]any{stored("mine-private", private(viewer)), stored("mine-pending", func(f map[string]any) { f["uid"], f["approved"] = viewer, false })}
	b.byID["granted"] = stored("granted", func(f map[string]any) { f["approved"] = false })
	b.byID["granted-but-approved"] = stored("granted-but-approved", func(f map[string]any) { f["private"] = true })
	b.grant = appscatalog.TesterGrant{Is: true, Apps: []string{"granted", "granted-but-approved"}}
	b.enabled, b.installs["mine-private"] = []string{"public"}, 3
	_, body, err := b.do(request{pattern: "/v1/apps", as: viewer, query: map[string]string{"include_reviews": "false"}})
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"mine-private", "public", "mine-pending", "granted"}) {
		t.Fatalf("list = %s, %v", body, err)
	}
	if !strings.Contains(body, `"id":"public","name":"App public","uid":"uid-test-owner","private":false,"approved":true`) ||
		strings.Count(body, `"enabled":true`) != 1 || !strings.Contains(body, `"installs":3`) {
		t.Fatalf("enabled and installs are per viewer and per app: %s", body)
	}
	if !slices.Contains(b.log, "installs:mine-private,mine-pending,granted") {
		t.Fatalf("only apps outside the snapshot are read from the counters: %v", b.log)
	}
}

func TestMineNeverShowsAnotherUsersPrivateApp(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.public = []map[string]any{stored("leaked-into-cache", private(stranger))}
	b.own = []map[string]any{stored("not-really-mine", private(stranger))}
	_, body, err := b.do(request{pattern: "/v1/apps", as: viewer})
	if err != nil || body != "[]" {
		t.Fatalf("a private app of another user is listed: %s, %v", body, err)
	}
}

func TestMineSortsByWeightedRatingWhenReviewsAreIncluded(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.public = []map[string]any{stored("unrated", nil), stored("loved", nil)}
	for i := range 6 {
		b.reviews["loved"] = append(b.reviews["loved"], rules.ReviewEntry{Reviewer: "uid-test-r" + string(rune('0'+i)), Fields: map[string]any{"score": 5.0}})
	}
	_, body, err := b.do(request{pattern: "/v1/apps", as: viewer})
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"loved", "unrated"}) ||
		!strings.Contains(body, `"rating_avg":5.0,"rating_count":6`) || !strings.Contains(body, `"rating_avg":null,"rating_count":0`) {
		t.Fatalf("list = %s, %v", body, err)
	}
}

func TestPopularListsApprovedPopularAppsMostInstalledFirst(t *testing.T) {
	t.Parallel()
	b := open(t)
	popular := func(f map[string]any) { f["is_popular"] = true }
	b.popular = []map[string]any{
		stored("few", popular), stored("many", popular),
		stored("gone-private", func(f map[string]any) { f["is_popular"], f["private"] = true, true }),
	}
	b.installs["few"], b.installs["many"] = 2, 90
	_, body, err := b.do(request{pattern: "/v1/apps/popular", as: viewer})
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"many", "few"}) {
		t.Fatalf("list = %s, %v", body, err)
	}
}

func TestListsHideThePaymentLinkFromAGooglePlayBuild(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.public = []map[string]any{stored("paid", func(f map[string]any) { f["payment_link"] = "https://buy.example.test/x" })}
	play := appscatalog.Config{PlayMinBuild: 600, PlayMode: true, PlayAccountKeySet: true}
	android := map[string]string{"X-App-Platform": "android", "X-App-Build": "700"}
	_, body, err := b.do(request{pattern: "/v1/approved-apps", headers: android, config: play})
	if err != nil || !strings.Contains(body, `"payment_link":null`) {
		t.Fatalf("a Play build gets no link: %s, %v", body, err)
	}
	_, body, err = b.do(request{pattern: "/v1/approved-apps", config: play})
	if err != nil || !strings.Contains(body, `"payment_link":"https://buy.example.test/x"`) {
		t.Fatalf("every other client gets the stored link: %s, %v", body, err)
	}
}

func TestAnUnreachableCacheOrCounterIsAFiveHundredWithItsReason(t *testing.T) {
	t.Parallel()
	for sentinel, reason := range map[error]apix.Reason{
		appscatalog.ErrCacheUnavailable:   appscatalog.ReasonCacheUnavailable,
		appscatalog.ErrSignalsUnavailable: appscatalog.ReasonCountersUnavailable,
	} {
		b := open(t)
		b.err = sentinel
		for _, pattern := range []string{"/v2/apps", "/v1/approved-apps", "/v1/apps/popular", "/v1/apps", "/v2/apps/search", "/v1/apps/enabled"} {
			_, _, err := b.do(request{pattern: pattern, as: viewer})
			refusal := refusalOf(t, err)
			if refusal.Status != 500 || refusal.Reason != reason || refusal.Detail != "Internal Server Error" {
				t.Fatalf("%s: refusal = %+v", pattern, refusal)
			}
		}
	}
}

func TestAStoreFaultPassesThroughForTheShellToMap(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.err = errors.New("firestore: unavailable")
	_, _, err := b.do(request{pattern: "/v2/apps"})
	var refusal *apix.Error
	if err == nil || errors.As(err, &refusal) {
		t.Fatalf("an unclassified fault is not given a response by the unit: %v", err)
	}
}

func TestQueryParametersAreRefusedInFastAPIsShape(t *testing.T) {
	t.Parallel()
	b := open(t)
	_, _, err := b.do(request{pattern: "/v2/apps", query: map[string]string{"limit": "500", "offset": "-1", "include_reviews": "maybe"}})
	refusal := refusalOf(t, err)
	raw, marshalErr := json.Marshal(refusal.Detail)
	if marshalErr != nil {
		t.Fatal(marshalErr)
	}
	want := `[{"type":"greater_than_equal","loc":["query","offset"],"msg":"greater_than_equal","input":"-1"},` +
		`{"type":"less_than_equal","loc":["query","limit"],"msg":"less_than_equal","input":"500"},` +
		`{"type":"bool_parsing","loc":["query","include_reviews"],"msg":"bool_parsing","input":"maybe"}]`
	if refusal.Status != 422 || string(raw) != want {
		t.Fatalf("refusal = %d %s", refusal.Status, raw)
	}
	if slices.Contains(b.log, "public") {
		t.Fatal("a refused request reads nothing")
	}
}

func TestStaticListsAndPlans(t *testing.T) {
	t.Parallel()
	b := open(t)
	_, body, err := b.do(request{pattern: "/v1/app-categories"})
	if err != nil || !strings.HasPrefix(body, `[{"title":"Conversation Analysis","id":"conversation-analysis"},`) || strings.Count(body, `"id"`) != 16 {
		t.Fatalf("categories = %s, %v", body, err)
	}
	_, body, err = b.do(request{pattern: "/v1/app-capabilities"})
	if err != nil || !strings.HasPrefix(body, `[{"title":"Chat","id":"chat","triggers":[],"actions":[],"scopes":[]},`) ||
		!strings.Contains(body, `{"title":"Read tasks","id":"read_tasks","doc_url":"https://docs.omi.me/doc/developer/apps/Import","description":"Access and read all user tasks (to-dos) through the OMI System. This gives the app access to all stored tasks."}`) {
		t.Fatalf("capabilities = %s, %v", body, err)
	}
	_, body, err = b.do(request{pattern: "/v1/app/proactive-notification-scopes"})
	if err != nil || !strings.Contains(body, `{"title":"User Memories","id":"user_facts"}`) {
		t.Fatalf("scopes = %s, %v", body, err)
	}
	_, body, err = b.do(request{pattern: "/v1/app/payment-plans"})
	if err != nil || body != `[{"title":"Monthly Recurring","id":"monthly_recurring"}]` {
		t.Fatalf("payment plans = %s, %v", body, err)
	}
	_, body, err = b.do(request{pattern: "/v1/app/plans", as: viewer})
	if err != nil || body != `[{"title":"Monthly Recurring","id":"monthly_recurring"}]` {
		t.Fatalf("plans = %s, %v", body, err)
	}
	_, body, err = b.do(request{pattern: "/v1/app/plans", as: viewer, config: appscatalog.Config{Reviewers: []string{viewer}}})
	if err != nil || body != `[]` {
		t.Fatalf("a marketplace reviewer is offered no plan: %s, %v", body, err)
	}
}

func TestEnabledAndTesterCheck(t *testing.T) {
	t.Parallel()
	b := open(t)
	_, body, err := b.do(request{pattern: "/v1/apps/enabled", as: viewer})
	if err != nil || body != `[]` {
		t.Fatalf("no enabled app is an empty list, not null: %s, %v", body, err)
	}
	b.enabled, b.grant = []string{"b", "a"}, appscatalog.TesterGrant{Is: true}
	_, body, err = b.do(request{pattern: "/v1/apps/enabled", as: viewer})
	if err != nil || body != `["b","a"]` {
		t.Fatalf("enabled = %s, %v", body, err)
	}
	_, body, err = b.do(request{pattern: "/v1/apps/tester/check", as: viewer})
	if err != nil || body != `{"is_tester":true}` {
		t.Fatalf("tester check = %s, %v", body, err)
	}
}

func TestUnitDeclaresEveryReasonOnce(t *testing.T) {
	t.Parallel()
	seen := map[apix.Reason]bool{}
	for _, reason := range append(appscatalog.Reasons(), apix.ShellReasons()...) {
		if seen[reason] {
			t.Fatalf("reason %q is declared twice, or is one of the shell's", reason)
		}
		seen[reason] = true
	}
}

func TestEveryRouteHasAFullPolicy(t *testing.T) {
	t.Parallel()
	unit := appscatalog.Unit(appscatalog.Ports{})
	if unit.Name != "apps-catalog" || len(unit.Routes) != 15 {
		t.Fatalf("unit %q has %d routes", unit.Name, len(unit.Routes))
	}
	patterns := map[string]bool{}
	for _, route := range unit.Routes {
		p := route.Policy
		user := slices.Contains(p.Auth, apix.AuthFirebaseUser)
		switch {
		case route.Method != "GET" || route.Handle == nil || patterns[route.Pattern]:
			t.Fatalf("%s %s: every route is a distinct GET with a handler", route.Method, route.Pattern)
		case len(p.Auth) == 0 || p.RateLimit != apix.NoRateLimit() || p.Timeout != apix.TimeoutDefault ||
			p.MaxBodyBytes != apix.BodyNone || p.Surface != apix.SurfaceFirstPartyApp || p.DataDomain != apix.DomainApps:
			t.Fatalf("%s: policy = %+v", route.Pattern, p)
		case user && (p.Deletion != apix.GateEnforced || !slices.Contains(p.Auth, apix.AuthAdminKeyUID)):
			t.Fatalf("%s: a user route sits behind the deletion gate and takes the impersonation form", route.Pattern)
		case !user && (p.Deletion != apix.GateNone || !slices.Equal(p.Auth, []apix.AuthClass{apix.AuthNone})):
			t.Fatalf("%s: a public route has no tenant", route.Pattern)
		}
		patterns[route.Pattern] = true
	}
	for _, public := range []string{"/v2/apps", "/v2/apps/capability/{capability_id}/grouped", "/v1/approved-apps", "/v1/app-categories", "/v1/apps/{app_id}/reviews"} {
		for _, route := range unit.Routes {
			if route.Pattern == public && slices.Contains(route.Policy.Auth, apix.AuthFirebaseUser) {
				t.Fatalf("%s is public in Python", public)
			}
		}
	}
}
