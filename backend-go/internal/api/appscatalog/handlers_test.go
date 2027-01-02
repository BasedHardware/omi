package appscatalog_test

import (
	"encoding/json"
	"errors"
	"net/http"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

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
	if out.Header["X-Omi-Catalog-Age"] != "" {
		t.Fatalf("unexpected catalog response header: %v", out.Header)
	}
}

func TestCurrentCatalogVisibility(t *testing.T) {
	b := open(t)
	b.public = []map[string]any{stored("gone", nil), stored("hidden", nil)}
	b.byID["gone"] = nil
	b.byID["hidden"] = stored("hidden", private(stranger))
	b.byID["added"] = stored("added", nil)
	b.enabled = []string{"added"}
	for _, pattern := range []string{"/v1/approved-apps", "/v1/apps", "/v2/apps/search"} {
		_, body, err := b.do(request{pattern: pattern, as: viewer})
		if err != nil || strings.Contains(body, "gone") || strings.Contains(body, "hidden") || strings.Contains(body, "added") != (pattern == "/v1/apps") {
			t.Fatalf("%s: %s %v", pattern, body, err)
		}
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
		t.Fatalf("an anonymous client gets the stored link: %s, %v", body, err)
	}
}

func TestSignedInListAttributesPaymentLink(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.public = []map[string]any{stored("paid", func(f map[string]any) { f["payment_link"] = "https://buy.example.test/x?promo=1" })}
	_, body, err := b.do(request{pattern: "/v1/apps", as: viewer})
	if err != nil || !strings.Contains(body, "client_reference_id=uid_"+viewer) || !strings.Contains(body, "promo=1") {
		t.Fatalf("signed-in list link = %s, %v", body, err)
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
	want := `[{"type":"greater_than_equal","loc":["query","offset"],"msg":"Input should be greater than or equal to 0","input":"-1","ctx":{"ge":0}},` +
		`{"type":"less_than_equal","loc":["query","limit"],"msg":"Input should be less than or equal to 100","input":"500","ctx":{"le":100}},` +
		`{"type":"bool_parsing","loc":["query","include_reviews"],"msg":"Input should be a valid boolean, unable to interpret input","input":"maybe"}]`
	if refusal.Status != 422 || string(raw) != want {
		t.Fatalf("refusal = %d %s", refusal.Status, raw)
	}
	if slices.Contains(b.log, "public") {
		t.Fatal("a refused request reads nothing")
	}
}

func TestSearchValidationMessages(t *testing.T) {
	t.Parallel()
	b := open(t)
	for raw, message := range map[string]string{
		"high":  "Input should be a valid number, unable to parse string as a number",
		"1e999": "Input should be less than or equal to 5",
		"-0.1":  "Input should be greater than or equal to 0",
	} {
		_, _, err := b.do(request{pattern: "/v2/apps/search", query: map[string]string{"rating": raw, "limit": "3.5"}})
		refusal := refusalOf(t, err)
		wire, marshalErr := json.Marshal(refusal.Detail)
		if marshalErr != nil || refusal.Status != 422 || !strings.Contains(string(wire), message) || !strings.Contains(string(wire), "Input should be a valid integer, unable to parse string as an integer") {
			t.Errorf("rating=%q: %d %s %v", raw, refusal.Status, wire, marshalErr)
		}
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
	var seen []apix.Reason
	for _, reason := range append(appscatalog.Reasons(), apix.ShellReasons()...) {
		if slices.Contains(seen, reason) {
			t.Fatalf("reason %q is declared twice, or is one of the shell's", reason)
		}
		seen = append(seen, reason)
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
		case route.Method != http.MethodGet || route.Handle == nil || patterns[route.Pattern]:
			t.Fatalf("%s %s: every route is a distinct GET with a handler", route.Method, route.Pattern)
		case len(p.Auth) == 0 || p.RateLimit != apix.NoRateLimit() || p.Timeout != apix.TimeoutDefault ||
			p.MaxBodyBytes != apix.BodyNone || p.Surface != apix.SurfaceFirstPartyApp || p.DataDomain != apix.DomainApps:
			t.Fatalf("%s: policy = %+v", route.Pattern, p)
		case user && (p.Deletion != apix.GateEnforced || !slices.Contains(p.Auth, apix.AuthAdminKeyUID)):
			t.Fatalf("%s: a user route sits behind the deletion gate and takes the impersonation form", route.Pattern)
		case !user && (p.Deletion != apix.GateNone || !slices.Equal(p.Auth, []apix.AuthClass{apix.AuthNone})):
			t.Fatalf("%s: a public route has no tenant", route.Pattern)
		case p.OptionalFirebaseAudience != slices.Contains([]string{"/v1/approved-apps", "/v2/apps", "/v2/apps/capability/{capability_id}/grouped", "/v1/apps/{app_id}/reviews"}, route.Pattern):
			t.Fatalf("%s: optional firebase audience = %t", route.Pattern, p.OptionalFirebaseAudience)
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
