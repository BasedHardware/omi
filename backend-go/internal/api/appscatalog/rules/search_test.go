package rules_test

import (
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

func named(index int, name, description string, installs int64) rules.Item {
	return rules.Item{Index: index, ID: name, Name: name, Description: description, Installs: installs}
}

func TestNormalizeQueryTrimsAndLowercases(t *testing.T) {
	t.Parallel()
	if query, ok := rules.NormalizeQuery("  Slack Bot "); !ok || query != "slack bot" {
		t.Fatalf("NormalizeQuery = %q, %v", query, ok)
	}
	if _, ok := rules.NormalizeQuery("   "); ok {
		t.Fatal("a blank query is no query")
	}
}

func TestMatchesNameOrDescriptionIgnoringCase(t *testing.T) {
	t.Parallel()
	app := named(0, "Slack Notifier", "Posts a SUMMARY to a channel", 0)
	for _, query := range []string{"slack", "summary", "notifier"} {
		if !rules.Matches(app, query) {
			t.Fatalf("%q should match", query)
		}
	}
	if rules.Matches(app, "discord") {
		t.Fatal("a word in neither field does not match")
	}
}

func TestDefaultSearchOrderRanksNameMatchesBeforeInstalls(t *testing.T) {
	t.Parallel()
	apps := []rules.Item{
		named(0, "Notes for slack", "x", 900), named(1, "Slack", "x", 1), named(2, "Slackbot", "x", 5),
		named(3, "Other", "works with slack", 5000),
	}
	got := ids(rules.SortSearch(apps, rules.SortDefault, "slack"))
	if want := []string{"Slack", "Slackbot", "Other", "Notes for slack"}; !slices.Equal(got, want) {
		t.Fatalf("order = %v, want %v", got, want)
	}
}

func TestSearchSortsByTheNamedOrder(t *testing.T) {
	t.Parallel()
	low, high := 2.0, 4.5
	apps := []rules.Item{
		{Index: 0, ID: "b", Name: "beta", RatingAvg: &high, Installs: 1},
		{Index: 1, ID: "a", Name: "Alpha", RatingAvg: &low, Installs: 7},
		{Index: 2, ID: "c", Name: "gamma", Installs: 3},
	}
	cases := []struct {
		name  string
		order rules.SearchSort
		want  []string
	}{
		{"no query and no sort is by name", rules.SortDefault, []string{"a", "b", "c"}},
		{"name descending", rules.SortNameDesc, []string{"c", "b", "a"}},
		{"name ascending", rules.SortNameAsc, []string{"a", "b", "c"}},
		{"rating descending counts unrated as zero", rules.SortRatingDesc, []string{"b", "a", "c"}},
		{"rating ascending counts unrated as zero", rules.SortRatingAsc, []string{"c", "a", "b"}},
		{"installs descending", rules.SortInstallsDesc, []string{"a", "c", "b"}},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			if got := ids(rules.SortSearch(apps, c.order, "")); !slices.Equal(got, c.want) {
				t.Fatalf("order = %v, want %v", got, c.want)
			}
		})
	}
}

func TestParseSortKnowsFiveNamesAndDefaultsTheRest(t *testing.T) {
	t.Parallel()
	for raw, want := range map[string]rules.SearchSort{
		"rating_desc": rules.SortRatingDesc, "rating_asc": rules.SortRatingAsc, "name_asc": rules.SortNameAsc,
		"name_desc": rules.SortNameDesc, "installs_desc": rules.SortInstallsDesc, "installs": rules.SortDefault,
		"": rules.SortDefault,
	} {
		if got := rules.ParseSort(raw); got != want {
			t.Fatalf("ParseSort(%q) = %d, want %d", raw, got, want)
		}
	}
}

func TestMeetsRatingTreatsUnratedAsZero(t *testing.T) {
	t.Parallel()
	if rules.MeetsRating(rules.Item{}, 0.5) {
		t.Fatal("an unrated app does not meet a positive minimum")
	}
	if !rules.MeetsRating(rules.Item{}, 0) {
		t.Fatal("an unrated app meets a minimum of zero")
	}
}
