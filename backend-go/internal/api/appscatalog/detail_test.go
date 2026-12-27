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
		`"reviews":[{"uid":"uid-test-stranger","rated_at":"2026-12-01T10:00:00Z","score":4.0,"review":"good","username":"","response":"","responded_at":null},{"uid":"uid-test-3"`,
		`"user_review":{"uid":"uid-test-viewer","rated_at":"2026-12-01T10:00:00Z","score":2.0,"review":""`,
		`"money_made":12.5,"usage_count":300`,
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
	if !slices.Contains(b.log, "tester") {
		t.Fatal("another user's private app is decided with the tester document")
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
		{"a tester asking for an approved private app", "approved-private", 403, "You are not authorized to view this app"},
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

func TestDetailNeedsCountedUsageForAPublicApp(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.byID["a"] = stored("a", nil)
	b.usageErr = appscatalog.ErrSignalsUnavailable
	_, _, err := b.do(detailOf("a", viewer))
	if refusal := refusalOf(t, err); refusal.Status != 500 || refusal.Reason != appscatalog.ReasonCountersUnavailable {
		t.Fatalf("refusal = %+v", refusal)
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
	reviewsOf := func(id string) request {
		return request{pattern: "/v1/apps/{app_id}/reviews", path: map[string]string{"app_id": id}}
	}
	_, body, err := b.do(reviewsOf("a"))
	want := `[{"uid":"uid-test-stranger","rated_at":"2026-12-01T10:00:00Z","score":4.0,"review":"good","username":"","response":"","responded_at":null}]`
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
