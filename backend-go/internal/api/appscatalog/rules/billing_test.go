package rules_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

func TestHidesPaymentLinksOnlyForAQualifyingAndroidBuild(t *testing.T) {
	t.Parallel()
	play := rules.PlayFacts{Platform: "android", Build: "700", MinBuild: 650, ModePlay: true, AccountKeySet: true}
	with := func(change func(*rules.PlayFacts)) rules.PlayFacts { f := play; change(&f); return f }
	cases := []struct {
		name  string
		facts rules.PlayFacts
		want  bool
	}{
		{"an Android build at the minimum in play mode", play, true},
		{"the platform is matched without case or padding", with(func(f *rules.PlayFacts) { f.Platform = " Android " }), true},
		{"iOS keeps its links", with(func(f *rules.PlayFacts) { f.Platform = "ios" }), false},
		{"no platform header keeps the links", with(func(f *rules.PlayFacts) { f.Platform = "" }), false},
		{"a build below the minimum keeps the links", with(func(f *rules.PlayFacts) { f.Build = "649" }), false},
		{"no minimum build means no build qualifies", with(func(f *rules.PlayFacts) { f.MinBuild = 0 }), false},
		{"a malformed build keeps the links", with(func(f *rules.PlayFacts) { f.Build = "7e2" }), false},
		{"a build longer than nine digits is malformed", with(func(f *rules.PlayFacts) { f.Build = "1234567890" }), false},
		{"without the account key nothing is hidden", with(func(f *rules.PlayFacts) { f.AccountKeySet = false }), false},
		{"stripe mode keeps the links for a viewer outside the cohort", with(func(f *rules.PlayFacts) { f.ModePlay = false }), false},
		{"stripe mode hides them for a viewer in the cohort", with(func(f *rules.PlayFacts) { f.ModePlay, f.InCohort = false, true }), true},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			if got := rules.HidesPaymentLinks(c.facts); got != c.want {
				t.Fatalf("HidesPaymentLinks = %v, want %v", got, c.want)
			}
		})
	}
}

func TestPaymentLinkCarriesTheViewerOrIsHidden(t *testing.T) {
	t.Parallel()
	stored := "https://buy.example.test/abc"
	if got := rules.PaymentLink(&stored, false, "uid-test-1"); got == nil || *got != stored+"?client_reference_id=uid_uid-test-1" {
		t.Fatalf("PaymentLink = %v", got)
	}
	if got := rules.PaymentLink(&stored, true, "uid-test-1"); got != nil {
		t.Fatalf("a Play client gets no link, got %q", *got)
	}
	if got := rules.PaymentLink(nil, false, "uid-test-1"); got != nil {
		t.Fatal("an app with no link has none")
	}
	empty := ""
	if got := rules.PaymentLink(&empty, true, "uid-test-1"); got == nil || *got != "" {
		t.Fatal("an empty stored link is left as stored")
	}
}

func TestPaymentLinkPreservesQueryAndFragment(t *testing.T) {
	t.Parallel()
	stored := "https://buy.example.test/x?promo=1#top"
	link := rules.PaymentLink(&stored, false, "a&b")
	if link == nil || *link != "https://buy.example.test/x?promo=1&client_reference_id=uid_a%26b#top" {
		t.Fatalf("unexpected payment link %v", link)
	}
	if again := rules.PaymentLink(link, false, "a&b"); again != link {
		t.Fatal("duplicated client reference")
	}
}
