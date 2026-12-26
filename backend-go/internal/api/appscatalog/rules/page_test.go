package rules_test

import (
	"math"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

func TestPaginateCountsThePageAndItsNeighbours(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name                 string
		total, offset, limit int
		count                int
		next, previous       bool
	}{
		{"first page of many", 45, 0, 20, 20, true, false},
		{"middle page", 45, 20, 20, 20, true, true},
		{"last partial page", 45, 40, 20, 5, false, true},
		{"offset past the end", 45, 60, 20, 0, false, true},
		{"largest offset", 45, math.MaxInt, 20, 0, false, true},
		{"empty list", 0, 0, 20, 0, false, false},
		{"exactly one page", 20, 0, 20, 20, false, false},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			page := rules.Paginate(c.total, c.offset, c.limit, "")
			if page.Count != c.count || page.HasNext != c.next || page.HasPrevious != c.previous || page.Links != nil {
				t.Fatalf("page = %+v", page)
			}
			from, to := rules.Window(c.total, c.offset, c.limit)
			if to-from != c.count {
				t.Fatalf("window [%d, %d) does not hold %d items", from, to, c.count)
			}
		})
	}
}

func TestPaginateLinksNameTheFilterAsCategory(t *testing.T) {
	t.Parallel()
	page := rules.Paginate(45, 20, 20, "chat")
	if page.Links == nil || page.Links.Next == nil || page.Links.Previous == nil {
		t.Fatalf("a middle page has both links: %+v", page.Links)
	}
	if got, want := *page.Links.Next, "/v2/apps?category=chat&offset=40&limit=20"; got != want {
		t.Fatalf("next = %q, want %q", got, want)
	}
	if got, want := *page.Links.Previous, "/v2/apps?category=chat&offset=0&limit=20"; got != want {
		t.Fatalf("previous = %q, want %q", got, want)
	}
	first := rules.Paginate(45, 0, 20, "chat")
	if first.Links == nil || first.Links.Previous != nil {
		t.Fatalf("the first page has no previous link: %+v", first.Links)
	}
}
