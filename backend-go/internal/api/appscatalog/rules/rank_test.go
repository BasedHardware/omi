package rules_test

import (
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

func rated(index int, id string, average float64, count int, installs int64) rules.Item {
	return rules.Item{Index: index, ID: id, Name: id, RatingAvg: &average, RatingCount: count, Installs: installs}
}

func TestScoreIsRatingSquaredTimesLogReviewsTimesRootLogInstalls(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name string
		app  rules.Item
		want float64
	}{
		{"an unrated app scores zero", rules.Item{Installs: 1000}, 0},
		{"a rated app with no installs scores zero", rated(0, "a", 5, 10, 0), 0},
		{"five stars from ten reviews and a hundred installs", rated(0, "a", 5, 10, 100), 5.1514},
		{"four stars keeps 0.64 of that", rated(0, "a", 4, 10, 100), 3.2969},
		{"a negative install counter counts as zero", rated(0, "a", 5, 10, -3), 0},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			if got := rules.Score(c.app); got != c.want {
				t.Fatalf("Score = %v, want %v", got, c.want)
			}
		})
	}
}

func TestWeightedRatingPullsFewRatingsTowardsThree(t *testing.T) {
	t.Parallel()
	if got := rules.WeightedRating(rules.Item{}); got != 3 {
		t.Fatalf("an unrated app = %v, want the prior 3", got)
	}
	if got := rules.WeightedRating(rated(0, "a", 5, 5, 0)); got != 4 {
		t.Fatalf("five ratings of 5 = %v, want 4", got)
	}
}

func TestSortsAreStableAndHighestFirst(t *testing.T) {
	t.Parallel()
	apps := []rules.Item{rated(0, "low", 3, 10, 50), rated(1, "tie-first", 5, 10, 100), rated(2, "tie-second", 5, 10, 100), rated(3, "most-installed", 5, 10, 400)}
	if got := ids(rules.ByScore(apps)); !slices.Equal(got, []string{"most-installed", "tie-first", "tie-second", "low"}) {
		t.Fatalf("ByScore = %v", got)
	}
	if got := ids(rules.ByInstalls(apps)); !slices.Equal(got, []string{"most-installed", "tie-first", "tie-second", "low"}) {
		t.Fatalf("ByInstalls = %v", got)
	}
	if got := ids(rules.ByWeightedRating(apps)); !slices.Equal(got, []string{"tie-first", "tie-second", "most-installed", "low"}) {
		t.Fatalf("ByWeightedRating = %v", got)
	}
	if apps[0].ID != "low" {
		t.Fatal("a sort changed its input")
	}
}

func TestScoreTiesBreakByInstalls(t *testing.T) {
	t.Parallel()
	apps := []rules.Item{{Index: 0, ID: "few", Installs: 1}, {Index: 1, ID: "many", Installs: 9}}
	if got := ids(rules.ByScore(apps)); !slices.Equal(got, []string{"many", "few"}) {
		t.Fatalf("ByScore = %v", got)
	}
}
