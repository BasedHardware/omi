package rules_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

func TestClampScoreKeepsZeroToFiveAndCountsGarbageAsZero(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name string
		in   any
		want float64
	}{
		{"in range", 4.5, 4.5}, {"above five", 9.0, 5}, {"negative", -1.0, 0}, {"a numeric string", "3.5", 3.5},
		{"text", "great", 0}, {"missing", nil, 0}, {"true counts as one", true, 1}, {"an integer", int64(4), 4},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			if got := rules.ClampScore(c.in); got != c.want {
				t.Fatalf("ClampScore = %v, want %v", got, c.want)
			}
		})
	}
}

func TestRatingAveragesEveryReviewIncludingThoseWithoutText(t *testing.T) {
	t.Parallel()
	if average, count := rules.Rating(nil); average != nil || count != 0 {
		t.Fatalf("no reviews = %v, %d", average, count)
	}
	entries := []rules.ReviewEntry{
		{Reviewer: "uid-test-1", Fields: map[string]any{"score": 5.0, "review": "good"}},
		{Reviewer: "uid-test-2", Fields: map[string]any{"score": 2.0, "review": ""}},
		{Reviewer: "uid-test-3", Fields: map[string]any{"score": 11.0, "review": "x"}},
	}
	average, count := rules.Rating(entries)
	if average == nil || *average != 4 || count != 3 {
		t.Fatalf("Rating = %v, %d; want 4, 3", average, count)
	}
	if rules.HasText(entries[1]) || !rules.HasText(entries[0]) {
		t.Fatal("only a review with text is listed")
	}
}

func TestBuildReviewRequiresTheWireModelsFields(t *testing.T) {
	t.Parallel()
	full := func() map[string]any {
		return map[string]any{
			"uid": "uid-test-1", "rated_at": "2026-12-01T10:00:00+00:00", "score": 4.0, "review": "good",
			"username": "tester", "response": "", "responded_at": "2026-12-02T10:00:00+00:00",
		}
	}
	review, ok := rules.BuildReview(full())
	if !ok || review.UID != "uid-test-1" || review.Score != 4 || review.RespondedAt == nil || *review.Username != "tester" {
		t.Fatalf("BuildReview = %+v, %v", review, ok)
	}
	minimal := map[string]any{"uid": "uid-test-1", "rated_at": "2026-12-01T10:00:00", "score": 4.0, "review": ""}
	if review, ok := rules.BuildReview(minimal); !ok || review.Username != nil || review.RespondedAt != nil {
		t.Fatalf("a review with only the required fields is accepted: %+v, %v", review, ok)
	}
	for name, breakIt := range map[string]func(map[string]any){
		"no uid":             func(f map[string]any) { delete(f, "uid") },
		"no rated_at":        func(f map[string]any) { delete(f, "rated_at") },
		"unparsable time":    func(f map[string]any) { f["rated_at"] = "soon" },
		"no score":           func(f map[string]any) { delete(f, "score") },
		"null review text":   func(f map[string]any) { f["review"] = nil },
		"numeric username":   func(f map[string]any) { f["username"] = 7.0 },
		"bad responded_at":   func(f map[string]any) { f["responded_at"] = "later" },
		"numeric response":   func(f map[string]any) { f["response"] = 1.0 },
		"score is not a num": func(f map[string]any) { f["score"] = "five" },
	} {
		fields := full()
		breakIt(fields)
		if _, ok := rules.BuildReview(fields); ok {
			t.Fatalf("%s: the review should be refused", name)
		}
	}
}
