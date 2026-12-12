package rules

import (
	"testing"
)

func TestBudget(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct{ limit, examine, pages int }{
		{1000, 60_000, 120},
		{100, 410, 10},
		{0, 10, 0},
		{10, 9, 0},
		{1001, 60_000, 0},
		{1000, 60_001, 0},
		{1, 61, 0},
	} {
		if got := PageBudget(tc.limit, tc.examine); got != tc.pages {
			t.Errorf("PageBudget(%d, %d) = %d, want %d", tc.limit, tc.examine, got, tc.pages)
		}
	}
}
