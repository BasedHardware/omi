package appscatalog_test

import (
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

func detailOf(id, as string) request {
	return request{pattern: "/v1/apps/{app_id}", as: as, path: map[string]string{"app_id": id},
		config: appscatalog.Config{ThumbnailBucket: "thumbs-test"}}
}

func entry(reviewer string, score float64, body string) rules.ReviewEntry {
	return rules.ReviewEntry{Reviewer: reviewer, Fields: map[string]any{
		"uid": reviewer, "rated_at": "2026-12-01T10:00:00+00:00", "score": score, "review": body, "username": "", "response": "",
	}}
}

func TestDetailServesAPublicAppWithItsSignals(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.byID["a"] = stored("a", func(f map[string]any) {
		f["payment_link"], f["thumbnails"], f["chat_prompt"] = "https://buy.example.test/a", []any{"t1"}, "be helpful"
		f["client_secret"] = "s3cret"
	})
	b.reviews["a"] = []rules.ReviewEntry{entry(stranger, 4, "good"), entry(viewer, 2, ""), entry("uid-test-3", 9, "great")}
	b.installs["a"], b.enabled, b.paid = 41, []string{"a"}, true
	b.usage = appscatalog.Usage{MoneyMade: 12.5, Count: 300}
	_, body, err := b.do(detailOf("a", viewer))
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{
		`"rating_avg":3.6666666666666665,"rating_count":3,"enabled":true`, `"installs":41`,
		`"payment_link":"https://buy.example.test/a?client_reference_id=uid_uid-test-viewer"`, `"is_user_paid":true`,
		`"thumbnail_urls":["https://storage.googleapis.com/thumbs-test/t1.jpg"]`, `"chat_prompt":"be helpful"`,
		`"reviews":[{"uid":"anon_f1009699d4fe4fea","rated_at":"2026-12-01T10:00:00Z","score":4.0,"review":"good","username":"","response":"","responded_at":null},{"uid":"anon_e36fc1d2d2657a0e"`,
		`"user_review":{"uid":"uid-test-viewer","rated_at":"2026-12-01T10:00:00Z","score":2.0,"review":""`,
		`"money_made":null,"usage_count":null`,
	} {
		if !strings.Contains(body, want) {
			t.Fatalf("detail lacks %s:\n%s", want, body)
		}
	}
	if strings.Contains(body, "s3cret") || strings.Contains(body, "client_secret") {
		t.Fatalf("detail carries a credential: %s", body)
	}
}

func TestDetailOfAPrivateAppHasNoUsageAndNeedsItsOwner(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.byID["p"] = stored("p", private(creator))
	b.usageErr = appscatalog.ErrSignalsUnavailable
	_, body, err := b.do(detailOf("p", creator))
	if err != nil || !strings.Contains(body, `"money_made":null,"usage_count":null`) || !strings.Contains(body, `"user_review":null`) {
		t.Fatalf("the owner sees their private app without usage counters: %s, %v", body, err)
	}
	_, _, err = b.do(detailOf("p", stranger))
	if refusal := refusalOf(t, err); refusal.Status != 404 || refusal.Detail != "App not found" || refusal.Reason != appscatalog.ReasonAppNotFound {
		t.Fatalf("a guessed private id does not exist: %+v", refusal)
	}
	if slices.Contains(b.log, "tester") {
		t.Fatal("tester status cannot override private detail visibility")
	}
}

func TestDetailRefusals(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.byID["approved-private"] = stored("approved-private", func(f map[string]any) { f["private"] = true })
	b.byID["pending"] = stored("pending", func(f map[string]any) { f["approved"] = false })
	b.byID["malformed"] = map[string]any{"id": "malformed"}
	b.byID["orphaned"] = stored("orphaned", owned("uid-test-leaving"))
	b.byID["bad-review"] = stored("bad-review", nil)
	b.reviews["bad-review"] = []rules.ReviewEntry{{Reviewer: stranger, Fields: map[string]any{"review": "no score or time"}}}
	b.deleting = map[string]bool{"uid-test-leaving": true}
	b.grant = appscatalog.TesterGrant{Is: true}
	cases := []struct {
		name, id string
		status   int
		detail   string
	}{
		{"an unknown id", "nope", 404, "App not found"},
		{"a tester asking for an approved private app", "approved-private", 404, "App not found"},
		{"another user's unapproved app", "pending", 404, "App not found"},
		{"a document the model refuses", "malformed", 404, "App not found"},
		{"an app whose creator is being deleted", "orphaned", 404, "App not found"},
		{"an app with a review the model refuses", "bad-review", 404, "App not found"},
	}
	for _, c := range cases {
		_, _, err := b.do(detailOf(c.id, viewer))
		if refusal := refusalOf(t, err); refusal.Status != c.status || refusal.Detail != c.detail {
			t.Fatalf("%s: refusal = %+v", c.name, refusal)
		}
	}
}

func TestDetailDoesNotReadUnusedCounters(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.byID["a"] = stored("a", nil)
	b.usageErr = appscatalog.ErrSignalsUnavailable
	_, body, err := b.do(detailOf("a", viewer))
	if err != nil || !strings.Contains(body, `"money_made":null,"usage_count":null`) {
		t.Fatalf("detail %s: %v", body, err)
	}
}

func TestAppViewerProjection(t *testing.T) {
	b := open(t)
	record := stored("a", func(f map[string]any) {
		f["disabled_error"], f["memory_prompt"], f["email"] = "hidden", "hidden", "never"
		f["chat_prompt"] = "Personal Facts and Context: hidden"
		f["payment_price_id"] = "never"
		f["external_integration"] = map[string]any{"webhook_url": "hidden", "chat_tools_manifest_url": "hidden", "triggers_on": "audio_bytes"}
	})
	b.byID["a"], b.public, b.enabled = record, []map[string]any{record}, []string{"a"}
	for _, pattern := range []string{"/v1/apps", "/v1/approved-apps", "/v2/apps/search"} {
		_, body, err := b.do(request{pattern: pattern, as: viewer})
		if err != nil || strings.Contains(body, "hidden") || !strings.Contains(body, `"webhook_url":""`) {
			t.Fatalf("%s: %s %v", pattern, body, err)
		}
	}
	out, body, err := b.do(detailOf("a", viewer))
	if err != nil || strings.Contains(body, "hidden") || strings.Contains(body, "never") || out.Header["X-App-Access-Review"] != `["capability:chat", "trigger:audio_bytes"]` {
		t.Fatalf("detail %s %v %v", body, out.Header, err)
	}
	b.access = []string{"trigger:audio_bytes", "capability:chat"}
	out, body, err = b.do(detailOf("a", creator))
	if err != nil || !strings.Contains(body, `"webhook_url":"hidden"`) || !strings.Contains(body, `"memory_prompt":"hidden"`) || strings.Contains(body, "never") || out.Header["X-App-Access-Review"] != "" {
		t.Fatalf("owner %s %v %v", body, out.Header, err)
	}
}

func TestReviewVisibility(t *testing.T) {
	b := open(t)
	b.reviews["a"] = []rules.ReviewEntry{entry(viewer, 4, "good")}
	req := request{pattern: "/v1/apps/{app_id}/reviews", path: map[string]string{"app_id": "a"}}
	for _, record := range []map[string]any{nil, stored("a", private(creator)), stored("a", func(f map[string]any) { f["approved"] = false }), stored("a", owned(stranger))} {
		b.byID["a"] = record
		b.deleting = map[string]bool{stranger: true}
		if _, body, err := b.do(req); err != nil || body != "[]" {
			t.Fatalf("hidden reviews %s %v", body, err)
		}
	}
	b.byID["a"] = stored("a", private(creator))
	req.as = creator
	if _, body, err := b.do(req); err != nil || !strings.Contains(body, viewer) {
		t.Fatalf("owner private reviews %s %v", body, err)
	}
	b.byID["a"] = stored("a", nil)
	for _, req.as = range []string{creator, viewer} {
		if _, body, err := b.do(req); err != nil || !strings.Contains(body, viewer) {
			t.Fatalf("visible reviews %s %v", body, err)
		}
	}
	// Cached allowed marker (b.deleting[creator]=false) must not hide a live deletion marker.
	b.deleting = map[string]bool{creator: false}
	b.currentDeleting = map[string]bool{creator: true}
	req.as = viewer
	if _, body, err := b.do(req); err != nil || body != "[]" {
		t.Fatalf("reviews must use CurrentDeleting: %s %v", body, err)
	}
}

func TestPublicCatalogPreservesAuthorIntegrationAddresses(t *testing.T) {
	t.Parallel()
	b := open(t)
	app := stored("a", func(f map[string]any) {
		f["external_integration"] = map[string]any{
			"triggers_on": "memory_creation",
			"webhook_url": "https://hook.example.test/secret",
		}
	})
	b.public = []map[string]any{app}
	b.byID["a"] = app
	_, anonBody, err := b.do(request{pattern: "/v1/approved-apps"})
	if err != nil || strings.Contains(anonBody, "hook.example.test") {
		t.Fatalf("anonymous public catalog leaked webhook_url: %s %v", anonBody, err)
	}
	_, authorBody, err := b.do(request{pattern: "/v1/approved-apps", as: creator})
	if err != nil || !strings.Contains(authorBody, "hook.example.test") {
		t.Fatalf("author public catalog stripped own webhook_url: %s %v", authorBody, err)
	}
}

func TestDetailTreatsAMarketplaceReviewerAsPaidAndHidesTheLinkFromPlay(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.byID["a"] = stored("a", func(f map[string]any) { f["payment_link"] = "https://buy.example.test/a" })
	r := detailOf("a", viewer)
	r.config = appscatalog.Config{Reviewers: []string{viewer}, PlayMinBuild: 600, PlayMode: true, PlayAccountKeySet: true}
	r.headers = map[string]string{"X-App-Platform": "android", "X-App-Build": "601"}
	_, body, err := b.do(r)
	if err != nil || !strings.Contains(body, `"is_user_paid":true`) || !strings.Contains(body, `"payment_link":null`) {
		t.Fatalf("body = %s, %v", body, err)
	}
}

func TestReviewsListsOnlyReviewsWithText(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.reviews["a"] = []rules.ReviewEntry{entry(stranger, 4, "good"), entry(viewer, 2, "")}
	b.byID["a"], b.byID["bad"] = stored("a", nil), stored("bad", nil)
	reviewsOf := func(id string) request {
		return request{pattern: "/v1/apps/{app_id}/reviews", path: map[string]string{"app_id": id}}
	}
	_, body, err := b.do(reviewsOf("a"))
	want := `[{"uid":"anon_f1009699d4fe4fea","rated_at":"2026-12-01T10:00:00Z","score":4.0,"review":"good","username":"","response":"","responded_at":null}]`
	if err != nil || body != want {
		t.Fatalf("reviews = %s, %v", body, err)
	}
	_, body, err = b.do(reviewsOf("none"))
	if err != nil || body != `[]` {
		t.Fatalf("an app with no reviews has an empty list: %s, %v", body, err)
	}
	b.reviews["bad"] = []rules.ReviewEntry{{Reviewer: stranger, Fields: map[string]any{"review": "text", "score": 4.0}}}
	_, _, err = b.do(reviewsOf("bad"))
	if refusal := refusalOf(t, err); refusal.Status != 500 || refusal.Reason != appscatalog.ReasonReviewMalformed {
		t.Fatalf("a listed review the model refuses is a 500: %+v", refusal)
	}
}
